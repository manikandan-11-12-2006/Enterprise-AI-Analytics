"""Cube Core REST client and backend-only JWT security-context signer.

Security boundary:
- Cube JWTs are minted ONLY on the trusted backend using `CUBE_API_SECRET`.
- Frontend-supplied security context, plant IDs, roles, or authorization claims
  are NEVER accepted or forwarded to Cube Core.
- Production deployment requires replacing the placeholder server-side policy map
  (`BACKEND_IDENTITY_POLICY`) with a verified Identity Provider (e.g. OIDC/SAML)
  and enterprise authorization directory mapping.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any

import httpx

from .cube_config import CubeConfig, load_cube_config


class CubeClientError(Exception):
    """Raised when Cube Core is unconfigured, unreachable, or returns an error."""


# Placeholder server-side identity-to-security-context policy.
# Production must resolve these claims from a verified IdP + RBAC/ABAC store.
BACKEND_IDENTITY_POLICY: dict[str, dict[str, Any]] = {
    "admin_user": {
        "role": "administrator",
        "plantIDs": ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
    },
    "default_user": {
        "role": "analyst",
        "plantIDs": ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
    },
    "viewer_user": {
        "role": "viewer",
        "plantIDs": ["PLT-CHN-01"],
    },
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def resolve_backend_security_context(
    user_id: str,
    verified_claims: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve trusted server-side role and security context for a backend-verified user."""
    if verified_claims is not None:
        return {
            "user_id": user_id,
            "role": str(verified_claims.get("role") or "unassigned"),
            "plantIDs": [str(p) for p in (verified_claims.get("plant_ids") or [])],
        }
    policy = BACKEND_IDENTITY_POLICY.get(
        user_id,
        {"role": "viewer", "plantIDs": []},
    )
    role = policy["role"]
    if user_id == "default_user":
        override_role = os.getenv("DEFAULT_USER_ROLE", "").strip().lower()
        if override_role in {"administrator", "analyst", "viewer"}:
            role = override_role
    return {
        "user_id": user_id,
        "role": role,
        "plantIDs": list(policy["plantIDs"]),
    }


def mint_backend_cube_jwt(
    user_id: str,
    secret: str,
    ttl_seconds: int = 300,
    verified_claims: dict[str, Any] | None = None,
) -> str:
    """Mint a short-lived HS256 Cube JWT strictly from backend-resolved claims."""
    if not secret:
        raise CubeClientError("CUBE_API_SECRET is not configured; cannot mint Cube JWT.")

    now = int(time.time())
    security_context = resolve_backend_security_context(user_id, verified_claims=verified_claims)

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + ttl_seconds,
        "role": security_context["role"],
        "securityContext": {
            "plantIDs": security_context["plantIDs"],
            "role": security_context["role"],
        },
    }

    header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url(signature)}"


class CubeClient:
    """HTTP client for Cube Core `/readyz`, `/cubejs-api/v1/meta`, and `/cubejs-api/v1/load`."""

    def __init__(
        self,
        config: CubeConfig | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config or load_cube_config()
        self._http_client = http_client

    def _require_live_config(self) -> None:
        if not self.config.is_live_configured:
            raise CubeClientError(
                "Live Cube Core is not configured (CUBE_API_URL and CUBE_API_SECRET are required)."
            )

    def _auth_headers(
        self,
        user_id: str,
        verified_claims: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        token = mint_backend_cube_jwt(
            user_id=user_id,
            secret=self.config.api_secret,
            ttl_seconds=self.config.jwt_ttl_seconds,
            verified_claims=verified_claims,
        )
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        user_id: str = "default_user",
        json_body: dict[str, Any] | None = None,
        require_auth: bool = True,
        verified_claims: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._require_live_config()
        url = f"{self.config.api_url}{path}"
        headers = self._auth_headers(user_id, verified_claims=verified_claims) if require_auth else {}

        try:
            if self._http_client is not None:
                resp = self._http_client.request(
                    method, url, headers=headers, json=json_body, timeout=self.config.timeout_seconds
                )
            else:
                with httpx.Client(timeout=self.config.timeout_seconds) as client:
                    resp = client.request(method, url, headers=headers, json=json_body)
        except httpx.HTTPError as exc:
            raise CubeClientError(f"Cube Core request failed ({type(exc).__name__}): {exc}") from exc

        if resp.status_code >= 400:
            raise CubeClientError(f"Cube Core returned HTTP {resp.status_code} for {path}.")

        try:
            return dict(resp.json())
        except ValueError as exc:
            raise CubeClientError(f"Cube Core returned non-JSON payload for {path}.") from exc

    def readyz(self) -> dict[str, Any]:
        """Check Cube Core `/readyz` readiness endpoint."""
        return self._request("GET", "/readyz", require_auth=False)

    def get_meta(
        self,
        user_id: str = "default_user",
        verified_claims: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fetch live Cube schema metadata from `/cubejs-api/v1/meta`."""
        return self._request(
            "GET",
            "/cubejs-api/v1/meta",
            user_id=user_id,
            require_auth=True,
            verified_claims=verified_claims,
        )

    def load(
        self,
        query: dict[str, Any],
        user_id: str = "default_user",
        verified_claims: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a validated query against `/cubejs-api/v1/load`."""
        return self._request(
            "POST",
            "/cubejs-api/v1/load",
            user_id=user_id,
            json_body={"query": query},
            require_auth=True,
            verified_claims=verified_claims,
        )
