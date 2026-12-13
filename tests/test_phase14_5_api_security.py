"""Phase 14.5 tests for API security, rate limiting, audit logging, and middleware."""

from __future__ import annotations

import logging
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from backend.api import create_app
from backend.auth import OidcConfig, OidcTokenVerifier
from backend.cube import CubeClient, CubeConfig
from backend.security import (
    RateLimitConfig,
    SecurityAuditLogger,
    SlidingWindowRateLimiter,
    redact_sensitive_data,
    resolve_client_ip,
    sanitize_correlation_id,
)
from enterprise_analytics_agent.tools import query_cube, result_formatter, set_cube_client
from tests.test_phase13_conversational_analytics import FULL_8_META, _fake_event


class _AuditCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


class TestPhase145ApiSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "sec_test.db"

    def tearDown(self) -> None:
        set_cube_client(None)
        self.tmpdir.cleanup()

    def test_sliding_window_rate_limiter_memory_bounds_and_forwarded_ip_spoofing(self) -> None:
        limiter = SlidingWindowRateLimiter(max_buckets=10)
        for i in range(25):
            allowed, retry = limiter.allow(f"ip:10.0.0.{i}", limit=5, window_seconds=60, now=100.0 + i)
            self.assertTrue(allowed)
            self.assertEqual(retry, 0)
        self.assertLessEqual(limiter.bucket_count, 10)

        # Forwarded IP spoofing prevention
        untrusted_cfg = RateLimitConfig(trust_proxy_headers=False)
        fake_req = SimpleNamespace(
            client=SimpleNamespace(host="198.51.100.9"),
            headers={"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"},
        )
        self.assertEqual(resolve_client_ip(fake_req, untrusted_cfg), "198.51.100.9")

        # Trusted proxy honors X-Forwarded-For only when socket IP is in trusted_proxy_ips
        trusted_cfg = RateLimitConfig(
            trust_proxy_headers=True,
            trusted_proxy_ips=frozenset({"127.0.0.1"}),
        )
        self.assertEqual(resolve_client_ip(fake_req, trusted_cfg), "198.51.100.9")
        proxied_req = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"x-forwarded-for": "203.0.113.7, 127.0.0.1"},
        )
        self.assertEqual(resolve_client_ip(proxied_req, trusted_cfg), "203.0.113.7")

    def test_sensitive_data_redaction_and_correlation_id_sanitization(self) -> None:
        self.assertEqual(sanitize_correlation_id("req-valid_123"), "req-valid_123")
        generated = sanitize_correlation_id("bad\nheader\x00value")
        self.assertTrue(generated.startswith("req-"))

        sample_jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJl"
        raw = {
            "authorization": f"Bearer {sample_jwt}",
            "cookie": "eai_auth_session=secret-session-val",
            "x-csrf-token": "csrf-12345",
            "api_secret": "super-secret",
            "nested": [f"Header Bearer {sample_jwt}", r"D:\data\sessions\analytics_sessions.db"],
        }
        redacted = redact_sensitive_data(raw)
        serialized = str(redacted)
        self.assertNotIn(sample_jwt, serialized)
        self.assertNotIn("secret-session-val", serialized)
        self.assertNotIn("csrf-12345", serialized)
        self.assertNotIn("super-secret", serialized)
        self.assertNotIn("analytics_sessions.db", serialized)

        audit = SecurityAuditLogger()
        ev = audit.emit(
            category="authentication",
            event_type="auth.test",
            outcome="denied",
            user_id="alice",
            client_ip="127.0.0.1",
            details=raw,
            correlation_id="corr-1",
        )
        self.assertEqual(ev["correlation_id"], "corr-1")
        self.assertEqual(ev["details"]["authorization"], "[REDACTED]")

    def test_security_headers_cors_size_limits_and_safe_exceptions(self) -> None:
        rate_cfg = RateLimitConfig(
            auth_rate_limit=2,
            auth_rate_window_seconds=60,
            user_rate_limit=2,
            ip_api_rate_limit=5,
            api_rate_window_seconds=60,
            max_request_body_bytes=2048,
        )
        app = create_app(session_db_path=self.db_path, rate_limit_config=rate_cfg)

        @app.get("/api/test-crash")
        def _crash():
            raise RuntimeError("boom with secret CUBE_API_SECRET")

        class _OkRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                yield _fake_event(text="ok")

        app.state.runner = _OkRunner()
        client = TestClient(app, raise_server_exceptions=False)

        # 1. Security headers + correlation ID + CORS
        r_health = client.get(
            "/api/health",
            headers={"Origin": "http://localhost:5173", "X-Request-ID": "trace-abc-1"},
        )
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.headers.get("x-request-id"), "trace-abc-1")
        self.assertEqual(r_health.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r_health.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r_health.headers.get("cache-control"), "no-store")
        self.assertEqual(r_health.headers.get("access-control-allow-origin"), "http://localhost:5173")

        r_evil_cors = client.get("/api/health", headers={"Origin": "https://evil.example"})
        self.assertIsNone(r_evil_cors.headers.get("access-control-allow-origin"))

        # 2. Request size limit (Content-Length + streaming)
        big_msg = "x" * 3000
        r_big = client.post("/api/chat", json={"message": big_msg})
        self.assertEqual(r_big.status_code, 413)
        self.assertTrue(r_big.headers.get("x-request-id"))

        # Streaming chunked body exceeding 2048 bytes without Content-Length
        async def _chunked_gen():
            yield b'{"message":"'
            for _ in range(10):
                yield b"a" * 300
            yield b'"}'

        import asyncio

        async def _send_streamed():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                return await ac.post(
                    "/api/chat",
                    content=_chunked_gen(),
                    headers={"Content-Type": "application/json"},
                )

        r_stream = asyncio.run(_send_streamed())
        self.assertEqual(r_stream.status_code, 413)

        # 3. Pydantic max_length validation (422) for message > 4000? Using smaller body limit above,
        # test 422 on empty/missing message field
        r_422 = client.post("/api/chat", json={})
        self.assertEqual(r_422.status_code, 422)

        # 4. Safe unhandled 500 exception response (no stack trace or secret leakage)
        r_500 = client.get("/api/test-crash", headers={"X-Request-ID": "crash-id-1"})
        self.assertEqual(r_500.status_code, 500)
        self.assertEqual(r_500.json()["detail"], "Internal server error.")
        self.assertEqual(r_500.json()["correlation_id"], "crash-id-1")
        self.assertNotIn("CUBE_API_SECRET", r_500.text)

    def test_oidc_per_user_and_per_ip_rate_limits_and_audit_events(self) -> None:
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rsa_key = RSAKey.import_key(priv, parameters={"kid": "k1", "use": "sig", "alg": "RS256"})
        pub_jwk = rsa_key.as_dict(private=False)
        issuer = "https://idp.local.test/realms/poc"
        audience = "api://enterprise-ai-analytics"
        oidc_cfg = OidcConfig(
            app_env="development",
            auth_mode="oidc",
            issuer_url=issuer,
            client_id="ui-client",
            redirect_uri="http://127.0.0.1:8000/api/auth/callback",
            audience=audience,
            jwks_url=f"{issuer}/jwks.json",
            authorization_endpoint=f"{issuer}/authorize",
            token_endpoint=f"{issuer}/token",
        )
        verifier = OidcTokenVerifier(
            config=oidc_cfg,
            http_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(200, json={"keys": [pub_jwk]})
                    if str(req.url) == f"{issuer}/jwks.json"
                    else httpx.Response(404)
                )
            ),
        )
        cube_cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(
                config=cube_cfg,
                http_client=httpx.Client(
                    transport=httpx.MockTransport(
                        lambda req: httpx.Response(200, json=FULL_8_META)
                        if req.url.path == "/cubejs-api/v1/meta"
                        else httpx.Response(
                            200,
                            json={"data": [{"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"}]},
                        )
                    )
                ),
            )
        )

        rate_cfg = RateLimitConfig(
            auth_rate_limit=2,
            auth_rate_window_seconds=60,
            user_rate_limit=2,
            ip_api_rate_limit=10,
            api_rate_window_seconds=60,
            max_request_body_bytes=65536,
        )
        app = create_app(
            session_db_path=self.db_path,
            auth_config=oidc_cfg,
            oidc_verifier=verifier,
            rate_limit_config=rate_cfg,
        )

        class _Runner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                q = query_cube(measures=["Production.totalProductionQuantity"], dimensions=["Production.plantName"])
                fmt = result_formatter(q)
                yield _fake_event("query_cube", {}, q)
                yield _fake_event("result_formatter", {}, fmt)
                yield _fake_event(text="ok")

        app.state.runner = _Runner()
        client = TestClient(app)

        audit_logger_obj = logging.getLogger("security.audit")
        capture = _AuditCaptureHandler()
        audit_logger_obj.addHandler(capture)
        old_level = audit_logger_obj.level
        audit_logger_obj.setLevel(logging.INFO)
        try:
            # 1. Login brute-force / state-flood protection on /api/auth/login
            self.assertEqual(client.get("/api/auth/login", follow_redirects=False).status_code, 302)
            self.assertEqual(client.get("/api/auth/login", follow_redirects=False).status_code, 302)
            r_auth_rl = client.get("/api/auth/login", follow_redirects=False)
            self.assertEqual(r_auth_rl.status_code, 429)
            self.assertTrue(int(r_auth_rl.headers.get("retry-after", "0")) >= 1)

            # 2. Per-user rate limit & cross-user isolation
            now = int(time.time())
            tok_alice = jwt.encode(
                {"alg": "RS256", "typ": "JWT", "kid": "k1"},
                {"iss": issuer, "sub": "alice", "aud": audience, "exp": now + 300, "roles": ["analyst"]},
                rsa_key,
            )
            tok_bob = jwt.encode(
                {"alg": "RS256", "typ": "JWT", "kid": "k1"},
                {"iss": issuer, "sub": "bob", "aud": audience, "exp": now + 300, "roles": ["analyst"]},
                rsa_key,
            )

            # Alice hits user_rate_limit=2 (even if spoofing payload.user_id="bob")
            for _ in range(2):
                r = client.post(
                    "/api/chat",
                    headers={"Authorization": f"Bearer {tok_alice}"},
                    json={"message": "Show production", "user_id": "bob"},
                )
                self.assertEqual(r.status_code, 200)
            r_alice_429 = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {tok_alice}"},
                json={"message": "Show production", "user_id": "bob"},
            )
            self.assertEqual(r_alice_429.status_code, 429)
            self.assertTrue(int(r_alice_429.headers.get("retry-after", "0")) >= 1)

            # Bob still has his own independent quota
            r_bob = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {tok_bob}"},
                json={"message": "Show production"},
            )
            self.assertEqual(r_bob.status_code, 200)

            # 3. Unauthenticated request produces auth audit event and cannot bypass IP limit
            r_unauth = client.post("/api/chat", json={"message": "Show production"})
            self.assertEqual(r_unauth.status_code, 401)

            logs_joined = "\n".join(capture.records)
            self.assertIn("auth.login_started", logs_joined)
            self.assertIn("rate_limit.exceeded", logs_joined)
            self.assertIn("authz.allowed", logs_joined)
            self.assertIn("auth.missing_credentials", logs_joined)
            # Ensure no raw JWT appears in audit logs
            self.assertNotIn(tok_alice, logs_joined)
            self.assertNotIn(tok_bob, logs_joined)
        finally:
            audit_logger_obj.removeHandler(capture)
            audit_logger_obj.setLevel(old_level)
