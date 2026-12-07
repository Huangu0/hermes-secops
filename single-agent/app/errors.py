"""Structured error codes and exception helpers for single-agent."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, NoReturn, Optional


class ErrorCode(str, Enum):
    BAD_REQUEST = "BAD_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    AGENT_UNAVAILABLE = "AGENT_UNAVAILABLE"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    SCHEMA_PARSE_FAILED = "SCHEMA_PARSE_FAILED"
    KNOWLEDGE_UNAVAILABLE = "KNOWLEDGE_UNAVAILABLE"


class SingleAgentError(Exception):
    def __init__(
        self,
        status_code: int,
        code: ErrorCode | str,
        message: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = code.value if isinstance(code, ErrorCode) else str(code)
        self.message = message
        self.detail = detail or {}


def raise_error(
    status_code: int,
    code: ErrorCode | str,
    message: str,
    detail: Optional[Dict[str, Any]] = None,
) -> NoReturn:
    raise SingleAgentError(status_code=status_code, code=code, message=message, detail=detail)
