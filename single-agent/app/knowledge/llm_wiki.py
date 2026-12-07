"""
Default `llm-wiki` KnowledgeAdapter for isolated single-agent nodes.

Maintains a human-readable, Git-friendly Markdown wiki under `<profile_dir>/wiki/`:
  - SCHEMA.md : Wiki organization & curation contract
  - index.md  : Master catalog of pages
  - log.md    : Append-only chronological ingest/update log
  - raw/      : Completed run snapshots & source notes
  - entities/ : Local assets, IPs, and service profiles
  - runbooks/ : Zone-specific SOPs & playbooks
  - cases/    : Historical triage conclusions

Read path uses SQLite FTS5 indexing (zero LLM tokens, millisecond latency).
Write path uses a serialized background asyncio queue + lock so concurrent tasks
never corrupt Markdown files or block cross-network task execution.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import SingleAgentSettings
from ..errors import ErrorCode, raise_error
from ..security import redact_sensitive_text, safe_resolve_under
from ..store import SingleAgentStore
from .base import KnowledgeAdapter

logger = logging.getLogger("single_agent.knowledge.llm_wiki")

_DEFAULT_SCHEMA_MD = """# LLM Wiki Schema

本目录为当前隔离网智能体（`single-agent`）的持久化本地知识库（`llm-wiki` 范式）。

## 目录分层
- `raw/`：只读原始输入与跨网单次任务执行归档摘要
- `entities/`：隔离网资产、网关、核心服务与常见 IOC 实体页
- `runbooks/`：本网排查 SOP 与处置规范
- `cases/`：历史安全事件研判案例复盘
- `index.md`：全库页面结构化导航索引
- `log.md`：时间序变更与编译日志

## 维护约束
1. 任务执行中仅通过只读检索查阅知识，禁止并发直接覆盖页面。
2. 仅高价值确认结论在任务完成后通过串行异步编译队列沉淀至 `raw/` 与 `log.md`。
3. 严禁向 Wiki 写入密钥、Token、私钥或未脱敏敏感凭据。
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_FRONTMATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n+", re.DOTALL)
_SEED_INDEX_BEGIN = "<!-- BEGIN:SECOPS_CORPUS_INDEX -->"
_SEED_INDEX_END = "<!-- END:SECOPS_CORPUS_INDEX -->"


def _strip_frontmatter(text: str) -> str:
    return _FRONTMATTER_RE.sub("", text or "", count=1).lstrip("\n")


def _extract_title_and_summary(rel_path: str, text: str) -> tuple[str, str]:
    body = _strip_frontmatter(text)
    title = Path(rel_path).stem
    summary_lines: List[str] = []
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#") and title == Path(rel_path).stem:
            title = s.lstrip("#").strip()[:120] or title
            continue
        summary_lines.append(s.lstrip("#-* ").strip())
        if len(" ".join(summary_lines)) >= 180:
            break
    summary = " ".join(summary_lines)[:220]
    return title, summary


class LlmWikiAdapter(KnowledgeAdapter):
    backend_name = "llm-wiki"

    def __init__(self, settings: SingleAgentSettings, store: SingleAgentStore) -> None:
        self.settings = settings
        self.store = store
        self.wiki_root = (settings.profile_dir / "wiki").resolve()
        self._write_lock = asyncio.Lock()
        self._ingest_queue: Optional[asyncio.Queue[Dict[str, Any]]] = None
        self._worker_task: Optional[asyncio.Task] = None
        self._bootstrap_layout()

    def _bootstrap_layout(self) -> None:
        self.wiki_root.mkdir(parents=True, exist_ok=True)
        for sub in ("raw", "entities", "runbooks", "cases"):
            (self.wiki_root / sub).mkdir(parents=True, exist_ok=True)

        schema_path = self.wiki_root / "SCHEMA.md"
        if not schema_path.exists():
            schema_path.write_text(_DEFAULT_SCHEMA_MD, encoding="utf-8")

        index_path = self.wiki_root / "index.md"
        if not index_path.exists():
            index_path.write_text(
                f"# {self.settings.active_profile} · Wiki Index\n\n"
                "- [SCHEMA.md](SCHEMA.md) — Wiki 结构与维护约束\n"
                "- [log.md](log.md) — 知识变更日志\n",
                encoding="utf-8",
            )

        log_path = self.wiki_root / "log.md"
        if not log_path.exists():
            log_path.write_text(
                f"# {self.settings.active_profile} · Wiki Log\n\n"
                f"- `{_now_iso()}` 初始化本地 `llm-wiki` 知识库目录。\n",
                encoding="utf-8",
            )

        if self.settings.seed_kb_dir:
            self._sync_seed_corpus(self.settings.seed_kb_dir)

    def _sync_seed_corpus(self, corpus_dir: Path) -> None:
        """Idempotently import/update repository seed corpus when SEED_KB_DIR is configured."""
        root = corpus_dir.resolve()
        manifest_path = root / "manifest.json"
        if not manifest_path.is_file():
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed parsing SEED_KB_DIR manifest %s: %s", manifest_path, exc)
            return

        created = 0
        updated = 0
        index_entries: List[str] = []
        for entry in manifest.get("documents") or []:
            src_rel = str(entry.get("source") or "").strip()
            wiki_rel = str(entry.get("wiki_path") or "").strip()
            title = str(entry.get("title") or entry.get("id") or wiki_rel).strip()
            if not src_rel or not wiki_rel or not wiki_rel.endswith(".md"):
                continue
            try:
                src_file = safe_resolve_under(root, src_rel)
                dst_file = safe_resolve_under(self.wiki_root, wiki_rel)
            except Exception:
                continue
            if src_file.is_symlink() or not src_file.is_file() or dst_file.is_symlink():
                continue
            body = _strip_frontmatter(src_file.read_text(encoding="utf-8", errors="ignore"))
            if not body.strip():
                continue
            new_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
            old_sha = (
                hashlib.sha256(dst_file.read_text(encoding="utf-8", errors="ignore").encode("utf-8")).hexdigest()
                if dst_file.is_file()
                else ""
            )
            if not dst_file.is_file():
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                dst_file.write_text(body, encoding="utf-8")
                created += 1
            elif old_sha != new_sha:
                dst_file.write_text(body, encoding="utf-8")
                updated += 1
            index_entries.append(f"- [{title}]({wiki_rel})")

        if index_entries:
            idx_path = self.wiki_root / "index.md"
            existing = idx_path.read_text(encoding="utf-8", errors="ignore") if idx_path.is_file() else ""
            block = "\n".join([_SEED_INDEX_BEGIN, "## 安全运营默认知识库", *index_entries, _SEED_INDEX_END])
            pat = re.compile(re.escape(_SEED_INDEX_BEGIN) + r".*?" + re.escape(_SEED_INDEX_END), re.DOTALL)
            new_idx = pat.sub(block, existing, count=1) if pat.search(existing) else f"{existing.rstrip()}\n\n{block}\n"
            idx_path.write_text(new_idx, encoding="utf-8")

        if created or updated:
            with (self.wiki_root / "log.md").open("a", encoding="utf-8") as fh:
                fh.write(f"- `{_now_iso()}` [seed-sync] created={created} updated={updated} from `{root.name}`\n")

    def _scan_and_sync(self) -> None:
        docs: List[Dict[str, Any]] = []
        for md in sorted(self.wiki_root.rglob("*.md")):
            if md.is_symlink() or not md.is_file():
                continue
            resolved = md.resolve()
            if not resolved.is_relative_to(self.wiki_root):
                continue
            rel = resolved.relative_to(self.wiki_root).as_posix()
            parts = rel.split("/")
            category = parts[0] if len(parts) > 1 else "root"
            try:
                st = resolved.stat()
                text = resolved.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            title, summary = _extract_title_and_summary(rel, text)
            docs.append(
                {
                    "rel_path": rel,
                    "title": title,
                    "category": category,
                    "mtime_ns": st.st_mtime_ns,
                    "size_bytes": st.st_size,
                    "summary": summary,
                    "body": text[:32000],
                }
            )
        self.store.sync_wiki_documents(docs)

    async def list_index(self, *, category: Optional[str] = None) -> Dict[str, Any]:
        self._scan_and_sync()
        items = self.store.list_wiki_metadata(category=category)
        index_file = self.wiki_root / "index.md"
        index_md = ""
        if index_file.is_file():
            index_md = redact_sensitive_text(
                index_file.read_text(encoding="utf-8", errors="ignore"),
                min(65536, self.settings.max_response_bytes),
            )
        return {
            "backend": self.backend_name,
            "profile": self.settings.active_profile,
            "total": len(items),
            "index_markdown": index_md,
            "items": [
                {
                    "ref": item["rel_path"],
                    "title": item["title"],
                    "category": item["category"],
                    "size_bytes": item["size_bytes"],
                    "summary": item["summary"],
                }
                for item in items
            ],
        }

    async def search(self, query: str, *, top_k: int = 8) -> Dict[str, Any]:
        self._scan_and_sync()
        hits = self.store.search_wiki_fts(query, top_k=top_k)
        return {
            "backend": self.backend_name,
            "profile": self.settings.active_profile,
            "query": query,
            "count": len(hits),
            "hits": hits,
        }

    async def read_doc(self, ref: str) -> Dict[str, Any]:
        target = safe_resolve_under(self.wiki_root, ref)
        if target.is_symlink() or not target.is_file():
            raise_error(404, ErrorCode.NOT_FOUND, f"知识文档 [{ref}] 不存在")
        raw = target.read_text(encoding="utf-8", errors="ignore")
        rel = target.relative_to(self.wiki_root).as_posix()
        title, _ = _extract_title_and_summary(rel, raw)
        return {
            "backend": self.backend_name,
            "profile": self.settings.active_profile,
            "ref": rel,
            "title": title,
            "content": redact_sensitive_text(raw, self.settings.max_response_bytes),
        }

    def _ensure_worker(self) -> None:
        if self._ingest_queue is None:
            self._ingest_queue = asyncio.Queue(maxsize=128)
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._ingest_worker())

    async def _ingest_worker(self) -> None:
        assert self._ingest_queue is not None
        while True:
            rec = await self._ingest_queue.get()
            try:
                await self._write_run_note(rec)
            except Exception as exc:
                logger.warning("llm-wiki async ingest failed for %s: %s", rec.get("run_id"), exc)
            finally:
                self._ingest_queue.task_done()

    async def _write_run_note(self, rec: Dict[str, Any]) -> None:
        run_id = str(rec.get("run_id") or "")
        if not run_id:
            return
        safe_id = "".join(c for c in run_id if c.isalnum() or c in "-_")
        if not safe_id:
            return
        prompt_text = redact_sensitive_text(str(rec.get("prompt") or ""), 4096)
        result_text = redact_sensitive_text(str(rec.get("result_text") or ""), 16384)
        first_line = prompt_text.splitlines()[0][:90] if prompt_text else safe_id
        ts = _now_iso()

        async with self._write_lock:
            note_rel = f"raw/{safe_id}.md"
            note_path = self.wiki_root / note_rel
            note_md = (
                f"# 单次任务归档：{first_line}\n\n"
                f"- **Run ID**: `{safe_id}`\n"
                f"- **Profile**: `{self.settings.active_profile}`\n"
                f"- **Timestamp**: `{ts}`\n"
                f"- **Trace ID**: `{rec.get('trace_id') or '-'}`\n\n"
                f"## 任务输入\n\n{prompt_text}\n\n"
                f"## 执行结论\n\n{result_text}\n"
            )
            note_path.write_text(note_md, encoding="utf-8")

            log_path = self.wiki_root / "log.md"
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"- `{ts}` [ingest] 写入 `{note_rel}` — {first_line}\n")

            idx_path = self.wiki_root / "index.md"
            entry_line = f"- [{note_rel}]({note_rel}) — {first_line}\n"
            existing_idx = idx_path.read_text(encoding="utf-8", errors="ignore") if idx_path.is_file() else ""
            if note_rel not in existing_idx:
                with idx_path.open("a", encoding="utf-8") as fh:
                    if existing_idx and not existing_idx.endswith("\n"):
                        fh.write("\n")
                    fh.write(entry_line)

            self._scan_and_sync()

    async def enqueue_ingest(self, run_record: Dict[str, Any]) -> None:
        if run_record.get("memory_mode") != "read_write":
            return
        if run_record.get("status") != "succeeded" or not run_record.get("result_text"):
            return
        self._ensure_worker()
        assert self._ingest_queue is not None
        try:
            self._ingest_queue.put_nowait(run_record)
        except asyncio.QueueFull:
            logger.warning("llm-wiki ingest queue full; skipping %s", run_record.get("run_id"))

    async def close(self) -> None:
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except BaseException:
                pass
