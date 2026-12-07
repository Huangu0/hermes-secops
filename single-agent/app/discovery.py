"""
Read-only Tools & Skills discovery scoped strictly to ACTIVE_PROFILE.

Never reads or exposes `.env` secrets, API keys, MCP env variables, or auth headers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import SingleAgentSettings, validate_slug
from .errors import ErrorCode, raise_error
from .security import redact_sensitive_text, safe_resolve_under

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)

_BUILTIN_TOOL_CATALOG: Dict[str, Dict[str, Any]] = {
    "terminal": {"description": "受控本地终端命令执行", "risk_level": "high", "read_only": False},
    "file": {"description": "隔离区工作目录文件读取与排查", "risk_level": "medium", "read_only": False},
    "read_file": {"description": "只读文件内容查看", "risk_level": "low", "read_only": True},
    "search": {"description": "本地代码与日志检索", "risk_level": "low", "read_only": True},
    "web": {"description": "隔离区可控网络探测与 HTTP 请求", "risk_level": "medium", "read_only": True},
    "memory": {"description": "本地持久化记忆检索与读写", "risk_level": "low", "read_only": False},
    "todo": {"description": "会话内多步任务清单", "risk_level": "low", "read_only": True},
    "code_execution": {"description": "隔离沙箱脚本执行", "risk_level": "high", "read_only": False},
    "llm-wiki": {"description": "本地 llm-wiki Markdown 知识库读写与检索", "risk_level": "low", "read_only": False},
}


def _safe_load_yaml(text: str) -> Dict[str, Any]:
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(text)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        # Simple top-level key: value fallback when PyYAML is unavailable
        out: Dict[str, Any] = {}
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or ":" not in s:
                continue
            k, v = s.split(":", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v:
                out[k] = v
        return out


def _read_profile_meta(profile_dir: Path) -> Dict[str, Any]:
    meta_file = profile_dir / "profile_meta.json"
    if meta_file.is_file():
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _read_config_yaml(profile_dir: Path) -> Dict[str, Any]:
    cfg_file = profile_dir / "config.yaml"
    if cfg_file.is_file():
        try:
            return _safe_load_yaml(cfg_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _infer_mcp_risk(name: str, cfg: Dict[str, Any]) -> tuple[str, bool]:
    low_name = name.lower()
    if any(tok in low_name for tok in ("block", "isolate", "exec", "write", "delete", "patch")):
        return "high", False
    if cfg.get("readOnlyHint") is True:
        return "low", True
    return "medium", False


def list_active_profile_tools(settings: SingleAgentSettings) -> Dict[str, Any]:
    """Return active built-in tools & local MCP servers (strictly secret-free)."""
    pdir = settings.profile_dir
    meta = _read_profile_meta(pdir)
    cfg = _read_config_yaml(pdir)

    tools: List[Dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Built-in / configured toolsets (from profile_meta.json or config.yaml)
    enabled_toolsets: List[str] = []
    for cand in (meta.get("enabled_toolsets"), cfg.get("enabled_toolsets"), cfg.get("toolsets")):
        if isinstance(cand, list):
            enabled_toolsets.extend(str(x).strip() for x in cand if str(x).strip())
    disabled_tools = {
        str(x).strip()
        for x in (cfg.get("disabled_tools") or meta.get("disabled_tools") or [])
        if str(x).strip()
    }
    if not enabled_toolsets:
        enabled_toolsets = ["read_file", "search", settings.knowledge_backend]

    for tname in enabled_toolsets:
        if tname in disabled_tools or tname in seen:
            continue
        seen.add(tname)
        info = _BUILTIN_TOOL_CATALOG.get(tname, {})
        tools.append(
            {
                "name": tname,
                "source": "builtin",
                "description": info.get("description") or f"Hermes 内置工具/能力组 {tname}",
                "risk_level": info.get("risk_level", "medium"),
                "read_only": bool(info.get("read_only", False)),
            }
        )

    # 2. Local MCP servers defined in profile mcp_servers.json or config.yaml mcp_servers
    mcp_map: Dict[str, Any] = {}
    mcp_file = pdir / "mcp_servers.json"
    if mcp_file.is_file():
        try:
            raw_mcp = json.loads(mcp_file.read_text(encoding="utf-8"))
            if isinstance(raw_mcp, dict):
                inner = raw_mcp.get("mcpServers") or raw_mcp.get("servers") or raw_mcp
                if isinstance(inner, dict):
                    mcp_map.update(inner)
        except Exception:
            pass
    if isinstance(cfg.get("mcp_servers"), dict):
        mcp_map.update(cfg["mcp_servers"])

    for srv_name, srv_cfg in mcp_map.items():
        if not isinstance(srv_cfg, dict):
            continue
        sname = f"mcp/{srv_name}"
        if sname in seen:
            continue
        seen.add(sname)
        risk, ro = _infer_mcp_risk(str(srv_name), srv_cfg)
        transport = "http" if srv_cfg.get("url") else ("stdio" if srv_cfg.get("command") else "mcp")
        # Deliberately omit env / headers / URL credentials to enforce secret isolation
        tools.append(
            {
                "name": sname,
                "source": f"local_mcp:{transport}",
                "description": str(srv_cfg.get("description") or f"隔离区本地挂载 MCP 服务 ({srv_name})"),
                "risk_level": risk,
                "read_only": ro,
            }
        )

    return {
        "profile": settings.active_profile,
        "count": len(tools),
        "disabled_tools": sorted(disabled_tools),
        "tools": tools,
    }


def _skill_search_roots(settings: SingleAgentSettings) -> List[Path]:
    roots: List[Path] = []
    profile_skills = (settings.profile_dir / "skills").resolve()
    if profile_skills.is_dir():
        roots.append(profile_skills)
    for extra in settings.extra_skills_dirs:
        if extra.is_dir() and extra not in roots:
            roots.append(extra)
    return roots


def _parse_skill_markdown(raw_text: str, fallback_name: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    body = raw_text
    m = _FRONTMATTER_RE.match(raw_text)
    if m:
        meta = _safe_load_yaml(m.group(1))
        body = m.group(2)
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    elif not isinstance(tags, list):
        tags = []
    desc = str(meta.get("description") or "").strip()
    if not desc:
        for ln in body.splitlines():
            clean = ln.strip().lstrip("#").strip()
            if clean:
                desc = clean[:160]
                break
    return {
        "name": str(meta.get("name") or fallback_name).strip(),
        "description": desc,
        "tags": [str(t) for t in tags],
        "body": body.strip(),
    }


def list_active_profile_skills(settings: SingleAgentSettings) -> Dict[str, Any]:
    skills: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for root in _skill_search_roots(settings):
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if entry.is_symlink() or not entry.is_dir():
                continue
            slug = entry.name.strip().lower()
            if slug in seen or slug.startswith("."):
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file() or skill_md.is_symlink():
                continue
            resolved = skill_md.resolve()
            if not resolved.is_relative_to(root):
                continue
            try:
                parsed = _parse_skill_markdown(resolved.read_text(encoding="utf-8", errors="ignore"), slug)
            except Exception:
                continue
            seen.add(slug)
            skills.append(
                {
                    "skill_id": slug,
                    "name": parsed["name"],
                    "description": parsed["description"],
                    "tags": parsed["tags"],
                    "source_dir": root.name,
                }
            )
    return {
        "profile": settings.active_profile,
        "count": len(skills),
        "skills": skills,
    }


def get_active_profile_skill(settings: SingleAgentSettings, skill_name: str) -> Dict[str, Any]:
    slug = validate_slug(skill_name, "skill_name")
    for root in _skill_search_roots(settings):
        skill_dir = safe_resolve_under(root, slug)
        skill_md = skill_dir / "SKILL.md"
        if skill_md.is_file() and not skill_md.is_symlink():
            resolved = skill_md.resolve()
            if not resolved.is_relative_to(root):
                raise_error(403, ErrorCode.FORBIDDEN, "技能路径越界")
            raw = resolved.read_text(encoding="utf-8", errors="ignore")
            parsed = _parse_skill_markdown(raw, slug)
            return {
                "profile": settings.active_profile,
                "skill_id": slug,
                "name": parsed["name"],
                "description": parsed["description"],
                "tags": parsed["tags"],
                "content": redact_sensitive_text(raw, settings.max_response_bytes),
            }
    raise_error(404, ErrorCode.NOT_FOUND, f"技能 [{slug}] 不存在")
