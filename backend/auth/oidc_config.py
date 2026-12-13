"""OIDC and enterprise authentication configuration."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Literal

AuthMode = Literal["disabled", "oidc"]

DEFAULT_ROLE_PLANT_MAP: dict[str, list[str]] = {
    "administrator": ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
    "analyst": ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
    "viewer": ["PLT-CHN-01"],
}

# Fixed local development identity used ONLY when AUTH_MODE=disabled.
LOCAL_DEV_USER_ID = "default_user"


class OidcConfigurationError(Exception):
    """Raised when OIDC authentication configuration is invalid or incomplete."""


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_role_plant_map(raw: str | None) -> dict[str, list[str]]:
    if not raw or not raw.strip():
        return {k: list(v) for k, v in DEFAULT_ROLE_PLANT_MAP.items()}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise OidcConfigurationError("AUTH_ROLE_PLANT_MAP_JSON must be valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise OidcConfigurationError("AUTH_ROLE_PLANT_MAP_JSON must be a JSON object.")
    normalized: dict[str, list[str]] = {}
    for role_name, plants in parsed.items():
        if not isinstance(role_name, str) or not isinstance(plants, list):
            raise OidcConfigurationError(
                "AUTH_ROLE_PLANT_MAP_JSON entries must map role strings to lists of plant IDs."
            )
        normalized[role_name.strip().lower()] = [str(p).strip() for p in plants if str(p).strip()]
    return normalized


@dataclass(frozen=True)
class OidcConfig:
    """Immutable OIDC/BFF authentication configuration."""

    app_env: str = "development"
    auth_mode: AuthMode = "disabled"
    issuer_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = ""
    audience: str = ""
    jwks_url: str = ""
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    end_session_endpoint: str = ""
    scopes: str = "openid profile email"
    session_ttl_seconds: int = 28800
    state_ttl_seconds: int = 300
    cookie_secure: bool = False
    role_claim_name: str = "roles"
    role_plant_map: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_ROLE_PLANT_MAP.items()}
    )

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def is_oidc_configured(self) -> bool:
        has_endpoints = bool(self.jwks_url and self.authorization_endpoint and self.token_endpoint)
        return bool(self.issuer_url and self.client_id and self.redirect_uri and (has_endpoints or self.issuer_url))


def validate_auth_config(cfg: OidcConfig) -> None:
    """Fail-closed validation of authentication configuration."""
    if cfg.is_production and cfg.auth_mode != "oidc":
        raise OidcConfigurationError(
            "Production deployment requires AUTH_MODE=oidc; refusing to start with authentication disabled."
        )
    if cfg.auth_mode == "oidc":
        missing: list[str] = []
        if not cfg.issuer_url:
            missing.append("OIDC_ISSUER_URL")
        if not cfg.client_id:
            missing.append("OIDC_CLIENT_ID")
        if not cfg.redirect_uri:
            missing.append("OIDC_REDIRECT_URI")
        if missing:
            raise OidcConfigurationError(
                f"AUTH_MODE=oidc requires configuration for: {', '.join(missing)}"
            )
        if not cfg.audience:
            raise OidcConfigurationError(
                "AUTH_MODE=oidc requires OIDC_AUDIENCE (or OIDC_CLIENT_ID fallback)."
            )


def load_auth_config() -> OidcConfig:
    """Load OIDC/BFF configuration from environment variables and validate fail-closed rules."""
    app_env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    raw_mode = os.getenv("AUTH_MODE", "disabled").strip().lower()
    if raw_mode not in {"disabled", "oidc"}:
        raise OidcConfigurationError(f"Unsupported AUTH_MODE: {raw_mode!r}. Expected 'disabled' or 'oidc'.")
    auth_mode: AuthMode = raw_mode  # type: ignore[assignment]

    issuer_url = os.getenv("OIDC_ISSUER_URL", "").strip().rstrip("/")
    client_id = os.getenv("OIDC_CLIENT_ID", "").strip()
    client_secret = os.getenv("OIDC_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("OIDC_REDIRECT_URI", "").strip()
    audience = os.getenv("OIDC_AUDIENCE", "").strip() or client_id
    jwks_url = os.getenv("OIDC_JWKS_URL", "").strip()
    authorization_endpoint = os.getenv("OIDC_AUTHORIZATION_ENDPOINT", "").strip()
    token_endpoint = os.getenv("OIDC_TOKEN_ENDPOINT", "").strip()
    end_session_endpoint = os.getenv("OIDC_END_SESSION_ENDPOINT", "").strip()
    scopes = os.getenv("OIDC_SCOPES", "openid profile email").strip() or "openid profile email"
    role_claim_name = os.getenv("OIDC_ROLE_CLAIM", "roles").strip() or "roles"

    try:
        session_ttl_seconds = max(60, int(os.getenv("AUTH_SESSION_TTL_SECONDS", "28800")))
    except ValueError:
        session_ttl_seconds = 28800

    try:
        state_ttl_seconds = max(60, int(os.getenv("OIDC_STATE_TTL_SECONDS", "300")))
    except ValueError:
        state_ttl_seconds = 300

    cookie_secure = _parse_bool(os.getenv("AUTH_COOKIE_SECURE"), default=(app_env in {"production", "prod"}))
    role_plant_map = _parse_role_plant_map(os.getenv("AUTH_ROLE_PLANT_MAP_JSON"))

    cfg = OidcConfig(
        app_env=app_env,
        auth_mode=auth_mode,
        issuer_url=issuer_url,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        audience=audience,
        jwks_url=jwks_url,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        end_session_endpoint=end_session_endpoint,
        scopes=scopes,
        session_ttl_seconds=session_ttl_seconds,
        state_ttl_seconds=state_ttl_seconds,
        cookie_secure=cookie_secure,
        role_claim_name=role_claim_name,
        role_plant_map=role_plant_map,
    )
    validate_auth_config(cfg)
    return cfg


def resolve_role_and_plants(claims: dict[str, Any], cfg: OidcConfig) -> tuple[str, list[str]]:
    """Map verified OIDC claims to a server-side role and authorized plantIDs.

    Unknown or unassigned users fail closed with zero plant access (`plantIDs = []`).
    """
    candidates: list[str] = []
    for key in (cfg.role_claim_name, "roles", "role", "groups"):
        val = claims.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip().lower())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    candidates.append(item.strip().lower())

    matched_roles = [r for r in candidates if r in cfg.role_plant_map]
    if not matched_roles:
        return "unassigned", []

    # Choose the mapped role granting the broadest server-configured plant scope.
    best_role = max(matched_roles, key=lambda r: len(cfg.role_plant_map[r]))
    return best_role, list(cfg.role_plant_map[best_role])
