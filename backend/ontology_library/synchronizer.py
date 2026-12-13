"""Authenticated Studio-to-EAA synchronization verifier (HMAC-SHA256, timestamp, nonce, idempotency)."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass
from typing import Any

from .registry import OntologyRegistry

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SAFE_NONCE_RE = re.compile(r"^[A-Za-z0-9._-]{16,128}$")


class StudioSyncAuthError(Exception):
    """Raised when Studio sync authentication, timestamp, nonce, or idempotency fails."""

    def __init__(self, message: str, status_code: int = 401, error_code: str = "SYNC_UNAUTHORIZED") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


@dataclass(frozen=True)
class StudioSyncConfig:
    sync_secret: str = ""
    max_skew_seconds: int = 300


def load_studio_sync_config() -> StudioSyncConfig:
    secret = os.getenv("ONTOLOGY_SYNC_SECRET", "").strip()
    try:
        skew = max(30, int(os.getenv("ONTOLOGY_SYNC_MAX_SKEW_SECONDS", "300")))
    except ValueError:
        skew = 300
    return StudioSyncConfig(sync_secret=secret, max_skew_seconds=skew)


def compute_sync_signature(
    *,
    secret: str,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    idempotency_key: str,
    body_bytes: bytes,
) -> str:
    """Compute canonical `sha256=<hex>` HMAC-SHA256 signature for Studio sync requests."""
    body_sha256 = hashlib.sha256(body_bytes).hexdigest()
    canonical = f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{idempotency_key}\n{body_sha256}"
    digest = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class StudioSyncVerifier:
    """Enforces fail-closed HMAC, timestamp skew, single-use nonce, and idempotency."""

    def __init__(self, registry: OntologyRegistry, config: StudioSyncConfig | None = None) -> None:
        self.registry = registry
        self.config = config or load_studio_sync_config()

    def verify_and_check_idempotency(
        self,
        *,
        method: str,
        path: str,
        timestamp: str,
        nonce: str,
        idempotency_key: str,
        signature: str,
        body_bytes: bytes,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Validate request authenticity and return cached response if idempotent retry."""
        if not self.config.sync_secret:
            raise StudioSyncAuthError(
                "Studio synchronization secret is not configured.",
                status_code=503,
                error_code="SYNC_NOT_CONFIGURED",
            )

        if not timestamp or not nonce or not idempotency_key or not signature:
            raise StudioSyncAuthError(
                "Missing required synchronization authentication headers.",
                status_code=401,
                error_code="SYNC_MISSING_HEADERS",
            )

        if not _SAFE_NONCE_RE.match(nonce):
            raise StudioSyncAuthError(
                "Invalid X-Sync-Nonce format.",
                status_code=401,
                error_code="SYNC_INVALID_NONCE",
            )
        if not _SAFE_TOKEN_RE.match(idempotency_key):
            raise StudioSyncAuthError(
                "Invalid X-Idempotency-Key format.",
                status_code=401,
                error_code="SYNC_INVALID_IDEMPOTENCY_KEY",
            )

        try:
            ts_int = int(timestamp)
        except ValueError as exc:
            raise StudioSyncAuthError(
                "Invalid X-Sync-Timestamp.",
                status_code=401,
                error_code="SYNC_INVALID_TIMESTAMP",
            ) from exc

        current_ts = float(now if now is not None else time.time())
        if abs(current_ts - float(ts_int)) > self.config.max_skew_seconds:
            raise StudioSyncAuthError(
                "Synchronization timestamp expired or outside allowed skew.",
                status_code=401,
                error_code="SYNC_TIMESTAMP_EXPIRED",
            )

        expected_sig = compute_sync_signature(
            secret=self.config.sync_secret,
            method=method,
            path=path,
            timestamp=timestamp,
            nonce=nonce,
            idempotency_key=idempotency_key,
            body_bytes=body_bytes,
        )
        if not hmac.compare_digest(expected_sig, signature.strip()):
            raise StudioSyncAuthError(
                "Invalid synchronization signature.",
                status_code=401,
                error_code="SYNC_INVALID_SIGNATURE",
            )

        # Replay protection: single-use nonce within skew window.
        if not self.registry.consume_sync_nonce(nonce, ttl_seconds=self.config.max_skew_seconds):
            raise StudioSyncAuthError(
                "Synchronization nonce replay detected.",
                status_code=401,
                error_code="SYNC_REPLAY_DETECTED",
            )

        body_sha256 = hashlib.sha256(body_bytes).hexdigest()
        existing_event = self.registry.get_idempotent_sync_event(idempotency_key)
        if existing_event is not None:
            if existing_event["payload_sha256"] != body_sha256:
                raise StudioSyncAuthError(
                    "Idempotency key reused with a different payload.",
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                )
            return dict(existing_event["response"])

        return None

    def record_idempotent_response(
        self,
        *,
        idempotency_key: str,
        body_bytes: bytes,
        response: dict[str, Any],
    ) -> None:
        body_sha256 = hashlib.sha256(body_bytes).hexdigest()
        self.registry.save_idempotent_sync_event(
            idempotency_key=idempotency_key,
            payload_sha256=body_sha256,
            response=response,
        )
