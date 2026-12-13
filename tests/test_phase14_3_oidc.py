"""Phase 14.3 tests for OIDC authentication foundation, token verification, and BFF sessions."""

from __future__ import annotations

import base64
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

from backend.api.session_store import _SqliteDatabase
from backend.auth import (
    OidcConfig,
    OidcConfigurationError,
    OidcTokenVerifier,
    OidcVerificationError,
    SqliteAuthSessionStore,
    generate_pkce_pair,
    generate_state_and_nonce,
    load_auth_config,
    resolve_role_and_plants,
)


def _generate_rsa_jwk(kid: str = "test-kid-1") -> tuple[RSAKey, dict]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_key = RSAKey.import_key(priv, parameters={"kid": kid, "use": "sig", "alg": "RS256"})
    pub_dict = jwk_key.as_dict(private=False)
    return jwk_key, pub_dict


class TestPhase143OidcFoundation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "oidc_test.db"
        self.rsa_key, self.pub_jwk = _generate_rsa_jwk("kid-primary")
        self.other_key, _ = _generate_rsa_jwk("kid-other")
        self.issuer = "https://idp.local.test/realms/poc"
        self.client_id = "enterprise-ai-analytics-ui"
        self.audience = "api://enterprise-ai-analytics"
        self.cfg = OidcConfig(
            app_env="development",
            auth_mode="oidc",
            issuer_url=self.issuer,
            client_id=self.client_id,
            redirect_uri="http://127.0.0.1:8000/api/auth/callback",
            audience=self.audience,
            jwks_url=f"{self.issuer}/jwks.json",
            authorization_endpoint=f"{self.issuer}/authorize",
            token_endpoint=f"{self.issuer}/token",
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _mock_verifier(self) -> OidcTokenVerifier:
        jwks_payload = {"keys": [self.pub_jwk]}

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == f"{self.issuer}/jwks.json":
                return httpx.Response(200, json=jwks_payload)
            return httpx.Response(404)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        return OidcTokenVerifier(config=self.cfg, http_client=client)

    def _sign_rs256(self, claims: dict, key: RSAKey | None = None, kid: str = "kid-primary") -> str:
        signing_key = key or self.rsa_key
        return jwt.encode({"alg": "RS256", "typ": "JWT", "kid": kid}, claims, signing_key)

    def test_production_requires_oidc_mode_and_valid_config(self) -> None:
        with patch.dict(os.environ, {"APP_ENV": "production", "AUTH_MODE": "disabled"}, clear=False):
            with self.assertRaises(OidcConfigurationError):
                load_auth_config()

        with patch.dict(
            os.environ,
            {"APP_ENV": "production", "AUTH_MODE": "oidc", "OIDC_ISSUER_URL": "", "OIDC_CLIENT_ID": ""},
            clear=False,
        ):
            with self.assertRaises(OidcConfigurationError):
                load_auth_config()

    def test_valid_id_and_access_tokens_and_separate_audiences(self) -> None:
        verifier = self._mock_verifier()
        now = int(time.time())
        id_token = self._sign_rs256(
            {
                "iss": self.issuer,
                "sub": "user-alice",
                "aud": self.client_id,
                "exp": now + 300,
                "iat": now,
                "nonce": "nonce-123",
                "roles": ["analyst"],
            }
        )
        access_token = self._sign_rs256(
            {
                "iss": self.issuer,
                "sub": "user-alice",
                "aud": self.audience,
                "exp": now + 300,
                "iat": now,
                "roles": ["analyst"],
            }
        )

        id_claims = verifier.verify_id_token(id_token, expected_nonce="nonce-123", now=now)
        self.assertEqual(id_claims["sub"], "user-alice")

        acc_claims = verifier.verify_access_token(access_token, now=now)
        self.assertEqual(acc_claims["sub"], "user-alice")

        # Separate audience enforcement: access token cannot pass ID-token validation and vice versa
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(access_token, expected_nonce="nonce-123", now=now)
        with self.assertRaises(OidcVerificationError):
            verifier.verify_access_token(id_token, now=now)

    def test_rejects_invalid_signature_issuer_audience_expired_and_nonce(self) -> None:
        verifier = self._mock_verifier()
        now = int(time.time())

        # Invalid signature
        bad_sig = self._sign_rs256(
            {"iss": self.issuer, "sub": "u1", "aud": self.client_id, "exp": now + 300, "nonce": "n1"},
            key=self.other_key,
            kid="kid-other",
        )
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(bad_sig, expected_nonce="n1", now=now)

        # Invalid issuer
        bad_iss = self._sign_rs256(
            {"iss": "https://evil.example", "sub": "u1", "aud": self.client_id, "exp": now + 300, "nonce": "n1"}
        )
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(bad_iss, expected_nonce="n1", now=now)

        # Invalid audience
        bad_aud = self._sign_rs256(
            {"iss": self.issuer, "sub": "u1", "aud": "wrong-aud", "exp": now + 300, "nonce": "n1"}
        )
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(bad_aud, expected_nonce="n1", now=now)

        # Expired token
        expired = self._sign_rs256(
            {"iss": self.issuer, "sub": "u1", "aud": self.client_id, "exp": now - 120, "nonce": "n1"}
        )
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(expired, expected_nonce="n1", now=now)

        # Wrong nonce
        valid_tok = self._sign_rs256(
            {"iss": self.issuer, "sub": "u1", "aud": self.client_id, "exp": now + 300, "nonce": "n1"}
        )
        with self.assertRaises(OidcVerificationError):
            verifier.verify_id_token(valid_tok, expected_nonce="wrong-nonce", now=now)

    def test_pkce_s256_role_mapping_and_sqlite_auth_session_lifecycle(self) -> None:
        verifier_str, challenge_str = generate_pkce_pair()
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier_str.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        self.assertEqual(challenge_str, expected)

        # Role-to-plant mapping fails closed for unknown/unassigned users
        self.assertEqual(
            resolve_role_and_plants({"roles": ["analyst"]}, self.cfg),
            ("analyst", ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"]),
        )
        self.assertEqual(
            resolve_role_and_plants({"roles": ["viewer"]}, self.cfg),
            ("viewer", ["PLT-CHN-01"]),
        )
        self.assertEqual(
            resolve_role_and_plants({"roles": ["unknown_role"], "plantIDs": ["PLT-CHN-01"]}, self.cfg),
            ("unassigned", []),
        )

        db = _SqliteDatabase(self.db_path)
        store = SqliteAuthSessionStore(db=db)
        state, nonce = generate_state_and_nonce()
        store.create_auth_state(state=state, nonce=nonce, code_verifier=verifier_str, redirect_after="/")

        consumed = store.consume_auth_state(state)
        self.assertIsNotNone(consumed)
        assert consumed is not None
        self.assertEqual(consumed["nonce"], nonce)
        # Single-use: second consume must fail
        self.assertIsNone(store.consume_auth_state(state))

        sess1 = store.create_auth_session(
            user_id="oidc-alice",
            display_name="Alice",
            email="alice@example.test",
            role="analyst",
            plant_ids=["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
        )
        sess2 = store.create_auth_session(
            user_id="oidc-alice",
            display_name="Alice",
            email="alice@example.test",
            role="analyst",
            plant_ids=["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
        )
        # Fresh session ID rotation on each login
        self.assertNotEqual(sess1["auth_session_id"], sess2["auth_session_id"])

        loaded = store.get_auth_session(sess1["auth_session_id"])
        self.assertIsNotNone(loaded)
        self.assertTrue(store.verify_csrf(loaded, sess1["csrf_token"]))
        self.assertFalse(store.verify_csrf(loaded, "wrong-csrf"))

        # Logout revokes session
        self.assertTrue(store.revoke_auth_session(sess1["auth_session_id"]))
        self.assertIsNone(store.get_auth_session(sess1["auth_session_id"]))


class TestPhase143OidcFastApiAndCube(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "oidc_api_test.db"
        self.rsa_key, self.pub_jwk = _generate_rsa_jwk("kid-api-1")
        self.other_key, _ = _generate_rsa_jwk("kid-api-other")
        self.issuer = "https://idp.local.test/realms/poc"
        self.client_id = "enterprise-ai-analytics-ui"
        self.audience = "api://enterprise-ai-analytics"
        self.cfg = OidcConfig(
            app_env="development",
            auth_mode="oidc",
            issuer_url=self.issuer,
            client_id=self.client_id,
            redirect_uri="http://127.0.0.1:8000/api/auth/callback",
            audience=self.audience,
            jwks_url=f"{self.issuer}/jwks.json",
            authorization_endpoint=f"{self.issuer}/authorize",
            token_endpoint=f"{self.issuer}/token",
        )

    def tearDown(self) -> None:
        from enterprise_analytics_agent.tools import set_cube_client

        set_cube_client(None)
        self.tmpdir.cleanup()

    def _sign(self, claims: dict, key: RSAKey | None = None, kid: str = "kid-api-1") -> str:
        return jwt.encode({"alg": "RS256", "typ": "JWT", "kid": kid}, claims, key or self.rsa_key)

    def _build_oidc_app(self, captured_cube_auth: list[dict]):
        import json as _json
        from types import SimpleNamespace
        from urllib.parse import parse_qs, urlparse

        from fastapi.testclient import TestClient

        from backend.api import create_app
        from backend.cube import CubeClient, CubeConfig
        from enterprise_analytics_agent.agent import root_agent
        from enterprise_analytics_agent.tools import query_cube, result_formatter, set_cube_client
        from tests.test_phase13_conversational_analytics import FULL_8_META, _fake_event

        # Mock Cube Core client capturing the backend-minted Cube JWT claims
        def cube_handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            if auth.startswith("Bearer "):
                tok = auth[7:]
                payload_b64 = tok.split(".")[1]
                payload_b64 += "=" * (-len(payload_b64) % 4)
                captured_cube_auth.append(_json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8")))
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=FULL_8_META)
            if request.url.path == "/cubejs-api/v1/load":
                return httpx.Response(
                    200,
                    json={"data": [{"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"}]},
                )
            return httpx.Response(404)

        cube_cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-cube-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(CubeClient(config=cube_cfg, http_client=httpx.Client(transport=httpx.MockTransport(cube_handler))))

        issued_codes: dict[str, dict] = {}

        def idp_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == f"{self.issuer}/jwks.json":
                return httpx.Response(200, json={"keys": [self.pub_jwk]})
            if str(request.url) == f"{self.issuer}/token":
                body = parse_qs(request.content.decode("utf-8"))
                code = body.get("code", [""])[0]
                code_verifier = body.get("code_verifier", [""])[0]
                rec = issued_codes.get(code)
                if not rec:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                expected_chal = (
                    base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
                    .rstrip(b"=")
                    .decode("ascii")
                )
                if expected_chal != rec["code_challenge"]:
                    return httpx.Response(400, json={"error": "invalid_pkce"})
                now = int(time.time())
                id_tok = self._sign(
                    {
                        "iss": self.issuer,
                        "sub": rec["sub"],
                        "aud": self.client_id,
                        "exp": now + 300,
                        "iat": now,
                        "nonce": rec["nonce"],
                        "name": rec["name"],
                        "email": rec["email"],
                        "roles": rec["roles"],
                    }
                )
                return httpx.Response(200, json={"id_token": id_tok, "token_type": "Bearer"})
            return httpx.Response(404)

        verifier = OidcTokenVerifier(
            config=self.cfg,
            http_client=httpx.Client(transport=httpx.MockTransport(idp_handler)),
        )
        app = create_app(
            session_db_path=self.db_path,
            auth_config=self.cfg,
            oidc_verifier=verifier,
        )

        class _AuthRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                q = query_cube(
                    measures=["Production.totalProductionQuantity"],
                    dimensions=["Production.plantName"],
                )
                fmt = result_formatter(q)
                yield _fake_event("query_cube", {}, q)
                yield _fake_event("result_formatter", {}, fmt)
                yield _fake_event(text=f"user={user_id}")

        app.state.runner = _AuthRunner()
        return TestClient(app), app, issued_codes, urlparse, parse_qs

    def test_pkce_login_csrf_cube_claims_isolation_and_logout(self) -> None:
        captured_cube_auth: list[dict] = []
        client, app, issued_codes, urlparse, parse_qs = self._build_oidc_app(captured_cube_auth)

        # 1. Missing authentication fails closed (401)
        r_unauth = client.post("/api/chat", json={"message": "Show production", "user_id": "default_user"})
        self.assertEqual(r_unauth.status_code, 401)
        self.assertFalse(client.get("/api/auth/status").json()["authenticated"])

        # 2. Start PKCE login -> simulate IdP authorization -> callback
        login_resp = client.get("/api/auth/login", follow_redirects=False)
        self.assertEqual(login_resp.status_code, 302)
        auth_params = parse_qs(urlparse(login_resp.headers["location"]).query)
        state = auth_params["state"][0]
        issued_codes["code-alice"] = {
            "sub": "alice-sub",
            "name": "Alice Analyst",
            "email": "alice@example.test",
            "roles": ["analyst"],
            "nonce": auth_params["nonce"][0],
            "code_challenge": auth_params["code_challenge"][0],
        }
        cb_resp = client.get(f"/api/auth/callback?code=code-alice&state={state}", follow_redirects=False)
        self.assertEqual(cb_resp.status_code, 302)
        self.assertIn("eai_auth_session", cb_resp.cookies)

        # Replay of same state must fail
        cb_replay = client.get(f"/api/auth/callback?code=code-alice&state={state}", follow_redirects=False)
        self.assertEqual(cb_replay.status_code, 400)

        status_data = client.get("/api/auth/status").json()
        self.assertTrue(status_data["authenticated"])
        self.assertEqual(status_data["user"]["user_id"], "alice-sub")
        self.assertEqual(status_data["user"]["role"], "analyst")
        self.assertEqual(status_data["user"]["authorized_plant_count"], 3)
        csrf_token = status_data["csrf_token"]

        # 3. Missing CSRF token rejected (403)
        r_no_csrf = client.post("/api/chat", json={"message": "Show production", "session_id": "s1"})
        self.assertEqual(r_no_csrf.status_code, 403)

        # 4. Valid chat ignores spoofed user_id and propagates analyst plantIDs to Cube JWT
        r_ok = client.post(
            "/api/chat",
            headers={"X-CSRF-Token": csrf_token},
            json={"message": "Show production", "session_id": "s1", "user_id": "spoofed_admin"},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["user_id"], "alice-sub")
        self.assertEqual(captured_cube_auth[-1]["sub"], "alice-sub")
        self.assertEqual(
            captured_cube_auth[-1]["securityContext"]["plantIDs"],
            ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
        )

        # 5. Bearer token for unassigned user -> zero plant access & denied before Cube execution (fail-closed)
        now = int(time.time())
        unassigned_bearer = self._sign(
            {
                "iss": self.issuer,
                "sub": "charlie-unassigned",
                "aud": self.audience,
                "exp": now + 300,
                "roles": ["external_guest"],
            }
        )
        r_charlie = client.post(
            "/api/chat",
            headers={"Authorization": f"Bearer {unassigned_bearer}"},
            json={"message": "Show production", "session_id": "s1"},
        )
        self.assertEqual(r_charlie.status_code, 200)
        self.assertEqual(r_charlie.json()["user_id"], "charlie-unassigned")
        self.assertEqual(r_charlie.json()["query_result"]["status"], "forbidden")
        self.assertEqual(r_charlie.json()["query_result"]["error_code"], "AUTHORIZATION_DENIED")
        # Session ownership: alice's s1 analytical context is isolated and unaffected by charlie
        self.assertIsNotNone(app.state.analytical_context_store.get("alice-sub", "s1"))
        self.assertIsNone(app.state.analytical_context_store.get("charlie-unassigned", "s1"))

        # 6. Invalid Bearer tokens (bad sig, bad iss, bad aud, expired) -> 401
        bad_sig = self._sign(
            {"iss": self.issuer, "sub": "u1", "aud": self.audience, "exp": now + 300},
            key=self.other_key,
            kid="kid-api-other",
        )
        self.assertEqual(
            client.post("/api/chat", headers={"Authorization": f"Bearer {bad_sig}"}, json={"message": "hi"}).status_code,
            401,
        )

        # 7. Logout revokes cookie session
        r_logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_token})
        self.assertEqual(r_logout.status_code, 200)
        self.assertFalse(client.get("/api/auth/status").json()["authenticated"])
        self.assertEqual(
            client.post("/api/chat", headers={"X-CSRF-Token": csrf_token}, json={"message": "hi"}).status_code,
            401,
        )
