from typing import Dict, List, Optional
from fastapi import Request, WebSocket
from pydantic import BaseModel

from backend.config import settings
from backend.errors import ErrorCode, raise_api_error


class CurrentUser(BaseModel):
    user_id: str
    username: str
    role: str  # "platform_admin" | "agent_admin" | "readonly"
    allowed_profiles: List[str] = []


def _parse_user_from_headers(headers: Dict[str, str]) -> CurrentUser:
    lower = {k.lower(): v for k, v in headers.items()}

    if settings.auth_mode == "dev":
        user_id = lower.get("x-dev-user-id", "analyst-zhang")
        username = lower.get("x-dev-username", "张明（安全运营值班）")
        role = lower.get("x-dev-role", "platform_admin")
        if role not in ("platform_admin", "agent_admin", "readonly"):
            role = "platform_admin"
        allowed_raw = lower.get("x-dev-allowed-profiles", "")
        allowed = [p.strip() for p in allowed_raw.split(",") if p.strip()]
        return CurrentUser(
            user_id=user_id,
            username=username,
            role=role,
            allowed_profiles=allowed,
        )

    # AUTH_MODE == "platform": extract identity asserted by existing platform gateway/JWT/cookie
    user_id = lower.get("x-platform-user-id") or lower.get("x-user-id")
    if not user_id:
        raise_api_error(
            401,
            ErrorCode.UNAUTHORIZED,
            "未检测到平台登录态，请先登录安全运营平台",
        )
    username = lower.get("x-platform-username", user_id)
    role = lower.get("x-platform-role", "readonly")
    if role not in ("platform_admin", "agent_admin", "readonly"):
        role = "readonly"
    allowed_raw = lower.get("x-platform-allowed-profiles", "")
    allowed = [p.strip() for p in allowed_raw.split(",") if p.strip()]
    return CurrentUser(
        user_id=user_id,
        username=username,
        role=role,
        allowed_profiles=allowed,
    )


async def get_current_user(request: Request) -> CurrentUser:
    """Thin authentication abstraction (v1.2 §3.1)."""
    return _parse_user_from_headers(dict(request.headers))


async def get_current_ws_user(websocket: WebSocket) -> CurrentUser:
    """Thin WebSocket authentication abstraction (v1.2 §3.1)."""
    headers = dict(websocket.headers)
    if settings.auth_mode == "dev" and "x-dev-user-id" not in {k.lower() for k in headers}:
        q_user = websocket.query_params.get("dev_user")
        if q_user:
            headers["x-dev-user-id"] = q_user
    return _parse_user_from_headers(headers)


def require_manage_profile(user: CurrentUser, profile_name: Optional[str] = None) -> None:
    if user.role == "platform_admin":
        return
    if user.role == "agent_admin":
        if profile_name and profile_name in user.allowed_profiles:
            return
        if not profile_name and len(user.allowed_profiles) > 0:
            return
    raise_api_error(
        403,
        ErrorCode.FORBIDDEN,
        "当前账号无权执行管理变更操作（需要平台管理员或授权的 Agent 管理员角色）",
        {"role": user.role, "profile": profile_name},
    )


def require_platform_admin(user: CurrentUser) -> None:
    if user.role != "platform_admin":
        raise_api_error(
            403,
            ErrorCode.FORBIDDEN,
            "仅平台管理员可执行该操作",
            {"role": user.role},
        )


def build_bridge_headers(user: CurrentUser) -> Dict[str, str]:
    """Service-to-service headers injected by platform backend when forwarding to agent-bridge."""
    return {
        "X-Bridge-Token": settings.bridge_service_token,
        "X-User-Id": user.user_id,
        "X-User-Role": user.role,
        "X-Allowed-Profiles": ",".join(user.allowed_profiles),
    }


def resolve_deeplink_context(source_type: str, source_id: str) -> Dict[str, str]:
    """
    Thin deep-link context resolver (v1.2 §3.1).
    In AUTH_MODE=platform, replace body with platform MySQL query against alerts/tickets tables.
    """
    if source_type == "alert":
        return {
            "title": f"告警研判 · {source_id}",
            "context_markdown": (
                f"### 关联告警上下文（{source_id}）\n"
                f"- **告警级别**：高危（P1）\n"
                f"- **触发规则**：EDR 检测到异常 PowerShell 编码执行并外连未知境外 IP\n"
                f"- **受影响资产**：`prod-app-07.corp.local`（10.20.14.88，业务核心区）\n"
                f"- **外连目标**：`185.220.101.42:443`（首次出现，近 15 分钟建立 14 次连接）\n"
                f"- **请协助**：结合 SIEM 日志、资产画像与威胁情报库输出研判结论与处置建议（只查不处置）。"
            ),
        }
    if source_type == "ticket":
        return {
            "title": f"工单协助 · {source_id}",
            "context_markdown": (
                f"### 关联安全工单上下文（{source_id}）\n"
                f"- **工单类型**：WAF 误报核查与防护策略咨询\n"
                f"- **涉及产品**：边界 WAF 集群（华东一区）\n"
                f"- **现象描述**：财务结算接口 `/api/v2/settlement/export` 触发规则 `942100 (SQLi)` 拦截\n"
                f"- **请协助**：查询产品运维手册与规则配置，评估是否属于业务误报并给出精准加白建议。"
            ),
        }
    return {
        "title": f"深链会话 · {source_id}",
        "context_markdown": f"来源对象：`{source_type}:{source_id}`，请基于该对象开展安全分析。",
    }
