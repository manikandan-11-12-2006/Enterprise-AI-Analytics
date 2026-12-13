"""Stage 5 tests for Active Ontology Selection, Safe Switching, Rollback, and Concurrency."""

from __future__ import annotations

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from backend.api import create_app
from backend.auth import OidcConfig, OidcTokenVerifier
from backend.ontology import get_shared_ontology_connector, reset_shared_ontology_connector
from enterprise_analytics_agent.tools import cube_metadata_lookup, ontology_lookup, query_cube

CUSTOM_TTL = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/ontology/stage5-custom#> .

<https://example.org/ontology/stage5-custom> a owl:Ontology ;
    rdfs:label "Stage 5 Custom Ontology" ;
    rdfs:comment "Custom ontology for activation testing" .

ex:LidarModule a owl:Class ;
    rdfs:label "LiDAR Module" .

ex:SolidStateLidarX9 a ex:LidarModule, owl:NamedIndividual ;
    rdfs:label "Solid State LiDAR X9" .
"""


class TestStage5ActiveOntologySwitching(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "stage5.db"
        self.storage_dir = Path(self.tmpdir.name) / "imported"
        self.app = create_app(
            session_db_path=self.db_path,
            ontology_storage_dir=self.storage_dir,
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        reset_shared_ontology_connector()
        self.tmpdir.cleanup()

    def test_activate_lookup_rollback_and_existing_cube_preserved(self) -> None:
        # 1. Default active status
        act0 = self.client.get("/api/ontologies/active").json()
        self.assertTrue(act0["is_default"])
        self.assertEqual(act0["triple_count"], 1071)

        # 2. Import custom ontology -> remains inactive
        r_up = self.client.post(
            "/api/ontologies/import",
            files={"file": ("custom_stage5.ttl", CUSTOM_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Stage 5 Custom"},
        )
        self.assertEqual(r_up.status_code, 200)
        ont_id = r_up.json()["ontology_id"]
        self.assertFalse(r_up.json()["is_active"])

        # 3. Activation check preview
        chk = self.client.get(f"/api/ontologies/{ont_id}/activation-check").json()
        self.assertTrue(chk["eligible"])
        self.assertFalse(chk["cube_compatible"])

        # 4. Activate custom ontology -> ontology_lookup & SPARQL use new graph
        r_act = self.client.post(f"/api/ontologies/{ont_id}/activate")
        self.assertEqual(r_act.status_code, 200)
        self.assertEqual(r_act.json()["ontology_id"], ont_id)
        self.assertEqual(r_act.json()["previous_ontology"]["ontology_id"], "default-automotive")

        lk_custom = ontology_lookup("Solid State LiDAR X9")
        self.assertTrue(lk_custom["found"])
        self.assertTrue(any("SolidStateLidarX9" in m["uri"] for m in lk_custom["matches"]))

        # Existing synthetic Cube query still works
        q_syn = query_cube(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        self.assertEqual(q_syn["status"], "success")

        # 5. Roll back to default ontology -> ontology_lookup("AEB") & Cube catalog restored
        r_deact = self.client.post("/api/ontologies/deactivate")
        self.assertEqual(r_deact.status_code, 200)
        self.assertTrue(r_deact.json()["is_default"])
        lk_aeb = ontology_lookup("AEB")
        self.assertTrue(lk_aeb["found"])
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        self.assertTrue(meta["valid"])
        self.assertEqual(len(meta["ontology_cubes"]), 8)

    def test_failed_activation_preserves_previous_graph_and_rbac_enforced(self) -> None:
        # Missing ontology -> 404
        self.assertEqual(self.client.post("/api/ontologies/does-not-exist/activate").status_code, 404)

        # Import valid ontology, then corrupt its normalized.ttl on disk to simulate activation failure
        r_up = self.client.post(
            "/api/ontologies/import",
            files={"file": ("corrupt_test.ttl", CUSTOM_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Corrupt Test"},
        )
        ont_id = r_up.json()["ontology_id"]
        norm_path = self.app.state.ontology_storage.get_normalized_file_path(ont_id, 1)
        norm_path.write_text("@prefix invalid :::", encoding="utf-8")

        r_fail = self.client.post(f"/api/ontologies/{ont_id}/activate")
        self.assertEqual(r_fail.status_code, 422)
        # Previous default graph remains intact and queryable
        self.assertTrue(self.client.get("/api/ontologies/active").json()["is_default"])
        self.assertTrue(ontology_lookup("AEB")["found"])

        # RBAC: viewer denied activation in OIDC mode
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
        app_oidc = create_app(
            session_db_path=Path(self.tmpdir.name) / "oidc_s5.db",
            auth_config=oidc_cfg,
            oidc_verifier=verifier,
            ontology_storage_dir=self.storage_dir,
        )
        c_oidc = TestClient(app_oidc)
        viewer_tok = jwt.encode(
            {"alg": "RS256", "typ": "JWT", "kid": "k1"},
            {"iss": issuer, "sub": "viewer-1", "aud": audience, "exp": int(time.time()) + 300, "roles": ["viewer"]},
            rsa_key,
        )
        self.assertEqual(
            c_oidc.post(
                "/api/ontologies/default-automotive/activate",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            ).status_code,
            403,
        )

    def test_concurrent_activation_and_sparql_querying_safe(self) -> None:
        r_up = self.client.post(
            "/api/ontologies/import",
            files={"file": ("conc.ttl", CUSTOM_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Conc Test"},
        )
        ont_id = r_up.json()["ontology_id"]

        def worker(i: int) -> bool:
            if i % 4 == 0:
                res = self.client.post(f"/api/ontologies/{ont_id}/activate")
                return res.status_code == 200
            if i % 4 == 1:
                res = self.client.post("/api/ontologies/deactivate")
                return res.status_code == 200
            conn = get_shared_ontology_connector()
            rows = conn.query_service.search_concepts("Sensor")
            return isinstance(rows, list)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(16)))
        self.assertTrue(all(results))
