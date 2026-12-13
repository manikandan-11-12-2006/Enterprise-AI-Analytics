"""Phase 14.4 tests for centralized RBAC + ABAC authorization and plant-level access."""

from __future__ import annotations

import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from backend.api import create_app
from backend.auth import (
    AuthorizationService,
    OidcConfig,
    OidcTokenVerifier,
    authorize_cube_query,
)
from backend.cube import CubeClient, CubeConfig
from enterprise_analytics_agent.tools import (
    query_cube,
    reset_backend_user_claims,
    reset_backend_user_id,
    result_formatter,
    set_backend_user_claims,
    set_backend_user_id,
    set_cube_client,
)
from tests.test_phase13_conversational_analytics import FULL_8_META, _fake_event


class TestPhase144AuthorizationService(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = AuthorizationService()

    def test_administrator_analyst_viewer_and_unassigned_matrix(self) -> None:
        # Administrator: allowed Finance Revenue and all 8 domains
        d_admin = self.svc.authorize_cube_query(
            user_id="admin-sub",
            verified_claims={"role": "administrator", "plant_ids": ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"]},
            measures=["Finance.totalRevenueAmount"],
            dimensions=["Finance.currency"],
        )
        self.assertTrue(d_admin.allowed)
        self.assertTrue(d_admin.audit_id.startswith("authz-"))
        self.assertEqual(d_admin.to_audit_metadata()["decision"], "allowed")

        # Analyst: allowed Finance ProductionCost, DENIED Finance Revenue & purchaseOrderID
        d_analyst_cost = self.svc.authorize_cube_query(
            user_id="analyst-sub",
            verified_claims={"role": "analyst", "plant_ids": ["PLT-CHN-01", "PLT-PUN-02"]},
            measures=["Finance.totalProductionCost"],
            dimensions=["Finance.plantID"],
        )
        self.assertTrue(d_analyst_cost.allowed)

        d_analyst_rev = self.svc.authorize_cube_query(
            user_id="analyst-sub",
            verified_claims={"role": "analyst", "plant_ids": ["PLT-CHN-01", "PLT-PUN-02"]},
            measures=["Finance.totalRevenueAmount"],
            dimensions=["Finance.purchaseOrderID"],
        )
        self.assertFalse(d_analyst_rev.allowed)
        self.assertIn("Finance.totalRevenueAmount", d_analyst_rev.denied_members)
        self.assertIn("Finance.purchaseOrderID", d_analyst_rev.denied_members)

        # Viewer: allowed Production summary, DENIED Production.workOrderID and Finance/Sales/Supplier/Warranty
        d_viewer_ok = self.svc.authorize_cube_query(
            user_id="viewer-sub",
            verified_claims={"role": "viewer", "plant_ids": ["PLT-CHN-01"]},
            measures=["Production.totalProductionQuantity"],
            dimensions=["Production.plantName"],
        )
        self.assertTrue(d_viewer_ok.allowed)

        d_viewer_dim = self.svc.authorize_cube_query(
            user_id="viewer-sub",
            verified_claims={"role": "viewer", "plant_ids": ["PLT-CHN-01"]},
            measures=["Production.totalProductionQuantity"],
            dimensions=["Production.workOrderID"],
        )
        self.assertFalse(d_viewer_dim.allowed)
        self.assertIn("Production.workOrderID", d_viewer_dim.denied_members)

        for restricted_domain, measure in [
            ("Finance", "Finance.totalProductionCost"),
            ("Sales", "Sales.orderCount"),
            ("Supplier", "Supplier.supplierCount"),
            ("Warranty", "Warranty.claimCount"),
        ]:
            d_dom = self.svc.authorize_cube_query(
                user_id="viewer-sub",
                verified_claims={"role": "viewer", "plant_ids": ["PLT-CHN-01"]},
                measures=[measure],
            )
            self.assertFalse(d_dom.allowed)
            self.assertIn(restricted_domain, d_dom.denied_domains)

    def test_fail_closed_on_unknown_role_empty_plants_unknown_members_and_plant_filters(self) -> None:
        # Unknown role -> fail closed
        d_unk_role = authorize_cube_query(
            user_id="u1",
            verified_claims={"role": "super_hacker", "plant_ids": ["PLT-CHN-01"]},
            measures=["Product.productCount"],
        )
        self.assertFalse(d_unk_role.allowed)
        self.assertEqual(d_unk_role.role, "unassigned")

        # Empty plant assignments -> fail closed
        d_no_plants = authorize_cube_query(
            user_id="u2",
            verified_claims={"role": "analyst", "plant_ids": []},
            measures=["Product.productCount"],
        )
        self.assertFalse(d_no_plants.allowed)

        # Unknown Cube member -> fail closed even for administrator
        d_unk_mem = authorize_cube_query(
            user_id="admin-sub",
            verified_claims={"role": "administrator", "plant_ids": ["PLT-CHN-01"]},
            measures=["Production.secretProfitMargin"],
        )
        self.assertFalse(d_unk_mem.allowed)
        self.assertIn("Production.secretProfitMargin", d_unk_mem.unknown_members)

        # Unauthorized explicit plant filter -> fail closed
        d_bad_plant = authorize_cube_query(
            user_id="viewer-sub",
            verified_claims={"role": "viewer", "plant_ids": ["PLT-CHN-01"]},
            measures=["Production.totalProductionQuantity"],
            filters=[{"member": "Production.plantID", "operator": "equals", "values": ["PLT-PUN-02"]}],
        )
        self.assertFalse(d_bad_plant.allowed)
        self.assertIn("PLT-PUN-02", d_bad_plant.unauthorized_plants)


class TestPhase144LiveCubeAndFastApiIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "authz_test.db"

    def tearDown(self) -> None:
        set_cube_client(None)
        self.tmpdir.cleanup()

    def test_live_and_synthetic_query_cube_ignore_spoofed_role_and_emit_cube_jwt_claims(self) -> None:
        captured_jwts: list[dict] = []

        def cube_handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            if auth.startswith("Bearer "):
                pb = auth[7:].split(".")[1]
                pb += "=" * (-len(pb) % 4)
                captured_jwts.append(json.loads(base64.urlsafe_b64decode(pb).decode("utf-8")))
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=FULL_8_META)
            if request.url.path == "/cubejs-api/v1/load":
                return httpx.Response(
                    200,
                    json={"data": [{"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"}]},
                )
            return httpx.Response(404)

        # 1. Synthetic path ignores spoofed user_role="administrator" when backend identity is viewer_user
        set_cube_client(None)
        tok = set_backend_user_id("viewer_user")
        try:
            r_syn_denied = query_cube(
                measures=["Orders.totalRevenue"],
                dimensions=["Orders.productName"],
                user_role="administrator",
            )
            self.assertEqual(r_syn_denied["status"], "forbidden")
            self.assertEqual(r_syn_denied["error_code"], "AUTHORIZATION_DENIED")
            self.assertEqual(r_syn_denied["authorization"]["decision"], "denied")
        finally:
            reset_backend_user_id(tok)

        # 2. Live path enforces RBAC/ABAC and propagates verified claims into Cube JWT
        cube_cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(CubeClient(config=cube_cfg, http_client=httpx.Client(transport=httpx.MockTransport(cube_handler))))

        t_uid = set_backend_user_id("oidc-viewer")
        t_cls = set_backend_user_claims({"role": "viewer", "plant_ids": ["PLT-CHN-01"]})
        try:
            # Viewer denied Finance
            r_fin = query_cube(
                measures=["Finance.totalProductionCost"],
                dimensions=["Finance.plantID"],
                user_role="administrator",
            )
            self.assertEqual(r_fin["status"], "forbidden")
            self.assertEqual(r_fin["error_code"], "AUTHORIZATION_DENIED")

            # Viewer allowed Production with plantIDs=["PLT-CHN-01"] in Cube JWT
            r_prod = query_cube(
                measures=["Production.totalProductionQuantity"],
                dimensions=["Production.plantName"],
                user_role="administrator",
            )
            self.assertEqual(r_prod["status"], "success")
            self.assertEqual(r_prod["authorization"]["decision"], "allowed")
            self.assertEqual(captured_jwts[-1]["securityContext"]["plantIDs"], ["PLT-CHN-01"])
            self.assertEqual(captured_jwts[-1]["securityContext"]["role"], "viewer")
        finally:
            reset_backend_user_claims(t_cls)
            reset_backend_user_id(t_uid)

    def test_fastapi_oidc_evidence_audit_metadata_and_cross_user_isolation(self) -> None:
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rsa_key = RSAKey.import_key(priv, parameters={"kid": "k1", "use": "sig", "alg": "RS256"})
        pub_jwk = rsa_key.as_dict(private=False)
        issuer = "https://idp.local.test/realms/poc"
        audience = "api://enterprise-ai-analytics"
        cfg = OidcConfig(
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
            config=cfg,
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

        app = create_app(session_db_path=self.db_path, auth_config=cfg, oidc_verifier=verifier)

        class _AuthzRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                q = query_cube(measures=["Production.totalProductionQuantity"], dimensions=["Production.plantName"])
                fmt = result_formatter(q)
                yield _fake_event("query_cube", {}, q)
                yield _fake_event("result_formatter", {}, fmt)
                yield _fake_event(text="ok")

        app.state.runner = _AuthzRunner()
        client = TestClient(app)
        now = int(time.time())
        viewer_tok = jwt.encode(
            {"alg": "RS256", "typ": "JWT", "kid": "k1"},
            {"iss": issuer, "sub": "viewer-sub", "aud": audience, "exp": now + 300, "roles": ["viewer"]},
            rsa_key,
        )
        admin_tok = jwt.encode(
            {"alg": "RS256", "typ": "JWT", "kid": "k1"},
            {"iss": issuer, "sub": "admin-sub", "aud": audience, "exp": now + 300, "roles": ["administrator"]},
            rsa_key,
        )

        r_v = client.post(
            "/api/chat",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={"message": "Show production", "session_id": "shared-sid", "user_id": "admin-sub"},
        )
        self.assertEqual(r_v.status_code, 200)
        self.assertEqual(r_v.json()["user_id"], "viewer-sub")
        self.assertEqual(r_v.json()["evidence"]["authorization"]["role"], "viewer")
        self.assertEqual(r_v.json()["evidence"]["authorization"]["authorized_plant_count"], 1)

        r_a = client.post(
            "/api/chat",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"message": "Show production", "session_id": "shared-sid"},
        )
        self.assertEqual(r_a.status_code, 200)
        self.assertEqual(r_a.json()["evidence"]["authorization"]["role"], "administrator")
        self.assertEqual(r_a.json()["evidence"]["authorization"]["authorized_plant_count"], 3)
