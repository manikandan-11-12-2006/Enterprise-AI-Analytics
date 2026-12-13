"""Structured security audit logging, request correlation IDs, and sensitive-data redaction."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any

_CORRELATION_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_correlation_id", default=""
)

_SAFE_CORRELATION_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_DB_PATH_RE = re.compile(r"(?i)(?:[A-Za-z]:)?[^\s\"']*(?:analytics_sessions\.db|\.sqlite3?)\b")

_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "authorization",
    "cookie",
    "csrf",
    "id_token",
    "access_token",
    "refresh_token",
    "code_verifier",
    "client_secret",
    "api_secret",
    "api_key",
    "password",
    "secret",
    "token",
    "jwt",
    "nonce",
    "db_path",
)


def sanitize_correlation_id(raw: str | None) -> str:
    """Validate incoming X-Request-ID or generate a fresh correlation ID."""
    if raw and isinstance(raw, str):
        trimmed = raw.strip()
        if _SAFE_CORRELATION_RE.match(trimmed):
            return trimmed
    return f"req-{uuid.uuid4().hex[:16]}"


def set_correlation_id(correlation_id: str) -> contextvars.Token[str]:
    return _CORRELATION_ID.set(correlation_id)


def reset_correlation_id(token: contextvars.Token[str]) -> None:
    _CORRELATION_ID.reset(token)


def get_correlation_id() -> str:
    return _CORRELATION_ID.get()


def redact_sensitive_data(value: Any) -> Any:
    """Recursively redact secrets, tokens, cookies, CSRF values, and DB paths."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if any(marker in key_lower for marker in _SENSITIVE_KEY_MARKERS):
                sanitized[str(k)] = "[REDACTED]"
            else:
                sanitized[str(k)] = redact_sensitive_data(v)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, str):
        redacted = _BEARER_RE.sub("Bearer [REDACTED]", value)
        redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
        redacted = _DB_PATH_RE.sub("[REDACTED_DB_PATH]", redacted)
        return redacted
    return value


class SecurityAuditLogger:
    """Centralized structured security audit logger with automatic redaction."""

    def __init__(self, logger_name: str = "security.audit") -> None:
        self._logger = logging.getLogger(logger_name)

    def emit(
        self,
        *,
        category: str,
        event_type: str,
        outcome: str,
        user_id: str | None = None,
        client_ip: str | None = None,
        details: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """Emit a structured, redacted security audit event."""
        corr_id = correlation_id or get_correlation_id() or sanitize_correlation_id(None)
        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "correlation_id": corr_id,
            "category": category,
            "event_type": event_type,
            "outcome": outcome,
            "user_id": user_id or "anonymous",
            "client_ip": client_ip or "unknown",
            "details": redact_sensitive_data(details or {}),
        }
        serialized = json.dumps(record, separators=(",", ":"), default=str)
        if outcome in {"denied", "blocked", "error", "failed"}:
            self._logger.warning("SECURITY_AUDIT %s", serialized)
        else:
            self._logger.info("SECURITY_AUDIT %s", serialized)
        return record
