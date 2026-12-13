"""OIDC token verification (JWKS, issuer, audience, expiration, nonce) and PKCE helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from .oidc_config import OidcConfig

ALLOWED_JWT_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512")
MAX_CLOCK_SKEW_SECONDS = 30


class OidcVerificationError(Exception):
    """Raised when an OIDC token, JWKS fetch, or code exchange fails verification."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a high-entropy PKCE code_verifier and S256 code_challenge."""
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = _b64url(digest)
    return code_verifier, code_challenge


def generate_state_and_nonce() -> tuple[str, str]:
    """Generate cryptographically random state and nonce values."""
    return secrets.token_urlsafe(32), secrets.token_urlsafe(32)


class OidcTokenVerifier:
    """Verifies OIDC ID tokens and access tokens using JWKS and strict claim checks."""

    def __init__(
        self,
        config: OidcConfig,
        http_client: httpx.Client | None = None,
        jwks_cache_ttl_seconds: int = 300,
    ) -> None:
        self.config = config
        self._http_client = http_client
        self._jwks_cache_ttl_seconds = max(10, jwks_cache_ttl_seconds)
        self._lock = threading.RLock()
        self._discovery_cache: dict[str, Any] | None = None
        self._jwks_cache: KeySet | None = None
        self._jwks_fetched_at: float = 0.0

    def _http_get_json(self, url: str) -> dict[str, Any]:
        try:
            if self._http_client is not None:
                resp = self._http_client.get(url, timeout=10.0)
            else:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            raise OidcVerificationError(f"OIDC metadata request failed: {type(exc).__name__}") from exc
        if not isinstance(data, dict):
            raise OidcVerificationError("OIDC endpoint returned non-object JSON.")
        return data

    def get_discovery_metadata(self) -> dict[str, Any]:
        """Resolve OIDC endpoints from explicit config or `/.well-known/openid-configuration`."""
        with self._lock:
            if self._discovery_cache is not None:
                return dict(self._discovery_cache)

            if (
                self.config.authorization_endpoint
                and self.config.token_endpoint
                and self.config.jwks_url
            ):
                meta = {
                    "issuer": self.config.issuer_url,
                    "authorization_endpoint": self.config.authorization_endpoint,
                    "token_endpoint": self.config.token_endpoint,
                    "jwks_uri": self.config.jwks_url,
                    "end_session_endpoint": self.config.end_session_endpoint,
                }
                self._discovery_cache = meta
                return dict(meta)

            if not self.config.issuer_url:
                raise OidcVerificationError("OIDC_ISSUER_URL is not configured.")

            discovery_url = f"{self.config.issuer_url}/.well-known/openid-configuration"
            discovered = self._http_get_json(discovery_url)
            meta = {
                "issuer": discovered.get("issuer") or self.config.issuer_url,
                "authorization_endpoint": self.config.authorization_endpoint
                or discovered.get("authorization_endpoint", ""),
                "token_endpoint": self.config.token_endpoint
                or discovered.get("token_endpoint", ""),
                "jwks_uri": self.config.jwks_url or discovered.get("jwks_uri", ""),
                "end_session_endpoint": self.config.end_session_endpoint
                or discovered.get("end_session_endpoint", ""),
            }
            if not meta["authorization_endpoint"] or not meta["token_endpoint"] or not meta["jwks_uri"]:
                raise OidcVerificationError("OIDC discovery metadata is missing required endpoints.")
            self._discovery_cache = meta
            return dict(meta)

    def get_jwks(self, force_refresh: bool = False) -> KeySet:
        """Fetch and cache the IdP JWKS keyset."""
        with self._lock:
            now = time.time()
            if (
                not force_refresh
                and self._jwks_cache is not None
                and (now - self._jwks_fetched_at) < self._jwks_cache_ttl_seconds
            ):
                return self._jwks_cache

            jwks_uri = self.config.jwks_url or self.get_discovery_metadata()["jwks_uri"]
            raw_jwks = self._http_get_json(jwks_uri)
            try:
                key_set = KeySet.import_key_set(raw_jwks)
            except Exception as exc:
                raise OidcVerificationError(f"Invalid JWKS payload: {type(exc).__name__}") from exc
            self._jwks_cache = key_set
            self._jwks_fetched_at = now
            return key_set

    def build_authorization_url(self, state: str, nonce: str, code_challenge: str) -> str:
        """Build the OIDC Authorization Code + PKCE redirect URL."""
        meta = self.get_discovery_metadata()
        params = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": self.config.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{meta['authorization_endpoint']}?{urlencode(params)}"

    def exchange_code_for_tokens(self, code: str, code_verifier: str) -> dict[str, Any]:
        """Exchange an authorization code and PKCE code_verifier for OIDC tokens."""
        meta = self.get_discovery_metadata()
        token_url = meta["token_endpoint"]
        form_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri,
            "client_id": self.config.client_id,
            "code_verifier": code_verifier,
        }
        if self.config.client_secret:
            form_data["client_secret"] = self.config.client_secret

        try:
            if self._http_client is not None:
                resp = self._http_client.post(token_url, data=form_data, timeout=10.0)
            else:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(token_url, data=form_data)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            raise OidcVerificationError(f"OIDC token exchange failed: {type(exc).__name__}") from exc

        if not isinstance(payload, dict) or not payload.get("id_token"):
            raise OidcVerificationError("OIDC token response did not include an id_token.")
        return payload

    def _decode_and_verify_jwt(self, token: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if not token or not isinstance(token, str) or token.count(".") != 2:
            raise OidcVerificationError("Malformed JWT.")

        # Try cached JWKS first; refresh once if signature/key lookup fails (supports key rotation).
        last_exc: Exception | None = None
        for force_refresh in (False, True):
            key_set = self.get_jwks(force_refresh=force_refresh)
            try:
                decoded = jwt.decode(token, key_set, algorithms=list(ALLOWED_JWT_ALGORITHMS))
                header = dict(decoded.header)
                claims = dict(decoded.claims)
                alg = str(header.get("alg", ""))
                if alg not in ALLOWED_JWT_ALGORITHMS:
                    raise OidcVerificationError(f"Disallowed JWT algorithm: {alg!r}")
                return header, claims
            except JoseError as exc:
                last_exc = exc
                continue
            except OidcVerificationError:
                raise
            except Exception as exc:
                last_exc = exc
                break

        raise OidcVerificationError(f"JWT signature verification failed: {type(last_exc).__name__}")

    def _validate_common_claims(
        self,
        claims: dict[str, Any],
        expected_audience: str,
        now: float | None = None,
    ) -> None:
        current_ts = float(now if now is not None else time.time())

        iss = claims.get("iss")
        if not isinstance(iss, str) or iss.rstrip("/") != self.config.issuer_url.rstrip("/"):
            raise OidcVerificationError("Invalid token issuer.")

        aud = claims.get("aud")
        if isinstance(aud, str):
            aud_list = [aud]
        elif isinstance(aud, list):
            aud_list = [str(a) for a in aud]
        else:
            aud_list = []
        if expected_audience not in aud_list:
            raise OidcVerificationError("Invalid token audience.")

        exp = claims.get("exp")
        if not isinstance(exp, (int, float)):
            raise OidcVerificationError("Token missing numeric exp claim.")
        if current_ts > float(exp) + MAX_CLOCK_SKEW_SECONDS:
            raise OidcVerificationError("Token has expired.")

        nbf = claims.get("nbf")
        if nbf is not None:
            if not isinstance(nbf, (int, float)) or current_ts + MAX_CLOCK_SKEW_SECONDS < float(nbf):
                raise OidcVerificationError("Token is not yet valid (nbf).")

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise OidcVerificationError("Token missing subject (sub) claim.")

    def verify_id_token(
        self,
        id_token: str,
        expected_nonce: str,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Verify an OIDC ID token: JWKS signature, issuer, client_id audience, exp, and nonce."""
        _, claims = self._decode_and_verify_jwt(id_token)
        self._validate_common_claims(claims, expected_audience=self.config.client_id, now=now)

        # OIDC Core 3.1.3.7: if multiple audiences, azp must match client_id.
        aud = claims.get("aud")
        if isinstance(aud, list) and len(aud) > 1:
            if claims.get("azp") != self.config.client_id:
                raise OidcVerificationError("ID token azp claim does not match client_id.")

        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
            raise OidcVerificationError("Invalid or missing ID token nonce.")

        return claims

    def verify_access_token(
        self,
        access_token: str,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Verify an OIDC Bearer access token: JWKS signature, issuer, API audience, and exp."""
        _, claims = self._decode_and_verify_jwt(access_token)
        self._validate_common_claims(claims, expected_audience=self.config.audience, now=now)
        return claims
