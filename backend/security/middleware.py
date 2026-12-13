"""Pure ASGI security middleware for correlation IDs, security headers, and body size limits."""

from __future__ import annotations

import json
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .audit_logger import (
    SecurityAuditLogger,
    reset_correlation_id,
    sanitize_correlation_id,
    set_correlation_id,
)

SECURITY_HEADERS: dict[str, str] = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "geolocation=(), microphone=(), camera=()",
}


class _PayloadTooLargeError(Exception):
    """Internal signal raised when streaming request body exceeds max_body_bytes."""


class ApiSecurityMiddleware:
    """Enforces correlation IDs, HTTP security headers, and Content-Length + streaming body limits."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = 65536,
        path_max_body_bytes: dict[str, int] | None = None,
        audit_logger: SecurityAuditLogger | None = None,
    ) -> None:
        self.app = app
        self.max_body_bytes = max(1024, int(max_body_bytes))
        self.path_max_body_bytes = {
            k: max(1024, int(v)) for k, v in (path_max_body_bytes or {}).items()
        }
        self.audit_logger = audit_logger or SecurityAuditLogger()

    def _effective_limit(self, path: str) -> int:
        return self.path_max_body_bytes.get(path, self.max_body_bytes)

    def _header_value(self, headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
        target = name.lower()
        for k, v in headers:
            if k.lower() == target:
                return v.decode("latin-1")
        return None

    async def _send_413(
        self,
        send: Send,
        correlation_id: str,
        path: str,
        client_ip: str,
    ) -> None:
        self.audit_logger.emit(
            category="validation",
            event_type="request.payload_too_large",
            outcome="blocked",
            client_ip=client_ip,
            correlation_id=correlation_id,
            details={"path": path, "max_body_bytes": self.max_body_bytes},
        )
        body = json.dumps(
            {
                "detail": f"Request body exceeds maximum allowed size of {self.max_body_bytes} bytes.",
                "correlation_id": correlation_id,
            }
        ).encode("utf-8")
        resp_headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-request-id", correlation_id.encode("ascii")),
        ]
        for hk, hv in SECURITY_HEADERS.items():
            resp_headers.append((hk.encode("ascii"), hv.encode("ascii")))
        if path.startswith("/api/"):
            resp_headers.append((b"cache-control", b"no-store"))

        await send({"type": "http.response.start", "status": 413, "headers": resp_headers})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_headers = list(scope.get("headers") or [])
        path = str(scope.get("path") or "/")
        client = scope.get("client")
        client_ip = str(client[0]) if client else "unknown"

        raw_req_id = self._header_value(req_headers, b"x-request-id")
        correlation_id = sanitize_correlation_id(raw_req_id)
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        token = set_correlation_id(correlation_id)

        try:
            effective_max_bytes = self._effective_limit(path)
            # 1. Upfront Content-Length check
            raw_cl = self._header_value(req_headers, b"content-length")
            if raw_cl is not None:
                try:
                    cl_int = int(raw_cl.strip())
                    if cl_int > effective_max_bytes:
                        await self._send_413(send, correlation_id, path, client_ip)
                        return
                except ValueError:
                    pass

            # 2. Streaming byte-count wrapper + security header injector
            bytes_received = 0
            payload_too_large = False
            sent_413 = False

            async def limited_receive() -> Message:
                nonlocal bytes_received, payload_too_large
                message = await receive()
                if message.get("type") == "http.request":
                    chunk = message.get("body") or b""
                    bytes_received += len(chunk)
                    if bytes_received > effective_max_bytes:
                        payload_too_large = True
                        raise _PayloadTooLargeError()
                return message

            async def secured_send(message: Message) -> None:
                if payload_too_large:
                    # Suppress FastAPI's "error parsing the body" 400 so 413 is emitted cleanly.
                    return
                if message["type"] == "http.response.start":
                    headers = list(message.get("headers") or [])
                    existing = {k.lower() for k, _ in headers}
                    if b"x-request-id" not in existing:
                        headers.append((b"x-request-id", correlation_id.encode("ascii")))
                    for hk, hv in SECURITY_HEADERS.items():
                        hk_b = hk.encode("ascii")
                        if hk_b not in existing:
                            headers.append((hk_b, hv.encode("ascii")))
                    if path.startswith("/api/") and b"cache-control" not in existing:
                        headers.append((b"cache-control", b"no-store"))
                    message = {**message, "headers": headers}
                await send(message)

            try:
                await self.app(scope, limited_receive, secured_send)
            except _PayloadTooLargeError:
                pass

            if payload_too_large and not sent_413:
                sent_413 = True
                await self._send_413(send, correlation_id, path, client_ip)
        finally:
            reset_correlation_id(token)
