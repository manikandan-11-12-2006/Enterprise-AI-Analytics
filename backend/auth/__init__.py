"""Enterprise OIDC authentication foundation for Enterprise AI Analytics."""

from .auth_session_store import AuthSessionError, SqliteAuthSessionStore
from .authorization import (
    ALL_KNOWN_MEMBER_SET,
    KNOWN_CUBE_MEMBERS,
    ROLE_DOMAIN_PERMISSIONS,
    ROLE_MEMBER_PERMISSIONS,
    AuthorizationDecision,
    AuthorizationService,
    authorize_cube_query,
)
from .oidc_config import (
    DEFAULT_ROLE_PLANT_MAP,
    LOCAL_DEV_USER_ID,
    AuthMode,
    OidcConfig,
    OidcConfigurationError,
    load_auth_config,
    resolve_role_and_plants,
    validate_auth_config,
)
from .oidc_verifier import (
    OidcTokenVerifier,
    OidcVerificationError,
    generate_pkce_pair,
    generate_state_and_nonce,
)

__all__ = [
    "ALL_KNOWN_MEMBER_SET",
    "AuthMode",
    "AuthSessionError",
    "AuthorizationDecision",
    "AuthorizationService",
    "DEFAULT_ROLE_PLANT_MAP",
    "KNOWN_CUBE_MEMBERS",
    "LOCAL_DEV_USER_ID",
    "OidcConfig",
    "OidcConfigurationError",
    "OidcTokenVerifier",
    "OidcVerificationError",
    "ROLE_DOMAIN_PERMISSIONS",
    "ROLE_MEMBER_PERMISSIONS",
    "SqliteAuthSessionStore",
    "authorize_cube_query",
    "generate_pkce_pair",
    "generate_state_and_nonce",
    "load_auth_config",
    "resolve_role_and_plants",
    "validate_auth_config",
]
