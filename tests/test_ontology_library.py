"""Stage 2 tests for EAA Ontology Library, Manual Import, Studio Sync, and Activation."""

from __future__ import annotations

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
from backend.auth import OidcConfig, OidcTokenVerifier
from backend.ontology import reset_shared_ontology_connector
from backend.ontology_library import (
    DEFAULT_ONTOLOGY_ID,
    StudioSyncConfig,
    compute_sync_signature,
)

SAMPLE_TTL = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/ontology/test-studio#> .

<https://example.org/ontology/test-studio> a owl:Ontology ;
    rdfs:label "Test Studio Ontology" ;
    rdfs:comment "Synthetic test ontology" .

ex:Sensor a owl:Class ;
    rdfs:label "Sensor" .

ex:FrontRadar a ex:Sensor ;
    rdfs:label "Front Radar" .
"""

SAMPLE_TTL_V2 = SAMPLE_TTL + """
ex:Lidar a owl:Class ;
    rdfs:label "LiDAR" .
"""

SAMPLE_OWL_XML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:ex="https://example.org/ontology/owl-test#">
  <owl:Ontology rdf:about="https://example.org/ontology/owl-test">
    <rdfs:label>OWL XML Test</rdfs:label>
  </owl:Ontology>
  <owl:Class rdf:about="https://example.org/ontology/owl-test#Actuator">
    <rdfs:label>Actuator</rdfs:label>
  </owl:Class>
</rdf:RDF>
"""

SAMPLE_JSONLD = json.dumps(
    {
        "@context": {
            "owl": "http://www.w3.org/2002/07/owl#",
            "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
            "ex": "https://example.org/ontology/jsonld-test#",
        },
        "@id": "https://example.org/ontology/jsonld-test",
        "@type": "owl:Ontology",
        "rdfs:label": "JSON-LD Test",
        "@graph": [
            {"@id": "ex:Controller", "@type": "owl:Class", "rdfs:label": "Controller"}
        ],
    }
)


class TestStage2OntologyLibrary(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "ont_lib.db"
        self.storage_dir = Path(self.tmpdir.name) / "imported"
        self.sync_secret = "stage2-test-sync-secret-123456"
        self.app = create_app(
            session_db_path=self.db_path,
            ontology_storage_dir=self.storage_dir,
            ontology_sync_config=StudioSyncConfig(sync_secret=self.sync_secret, max_skew_seconds=300),
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        reset_shared_ontology_connector()
        self.tmpdir.cleanup()

    def _signed_sync_headers(
        self,
        body_bytes: bytes,
        *,
        ts: str | None = None,
        nonce: str = "nonce-1234567890abcdef",
        idem_key: str = "idem-key-001",
        secret: str | None = None,
    ) -> dict[str, str]:
        timestamp = ts or str(int(time.time()))
        sig = compute_sync_signature(
            secret=secret if secret is not None else self.sync_secret,
            method="POST",
            path="/api/ontologies/sync",
            timestamp=timestamp,
            nonce=nonce,
            idempotency_key=idem_key,
            body_bytes=body_bytes,
        )
        return {
            "Content-Type": "application/json",
            "X-Sync-Timestamp": timestamp,
            "X-Sync-Nonce": nonce,
            "X-Idempotency-Key": idem_key,
            "X-Sync-Signature": sig,
        }

    def test_manual_import_formats_validation_versioning_and_deduplication(self) -> None:
        # 1. Valid Turtle upload -> v1, never auto-activated
        r_ttl = self.client.post(
            "/api/ontologies/import",
            files={"file": ("studio_export.ttl", SAMPLE_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Studio Export", "description": "Manual TTL"},
        )
        self.assertEqual(r_ttl.status_code, 200)
        d1 = r_ttl.json()
        self.assertEqual(d1["status"], "imported")
        self.assertEqual(d1["version"], 1)
        self.assertFalse(d1["is_active"])
        self.assertGreater(d1["triple_count"], 0)
        ont_id = d1["ontology_id"]

        # 2. Duplicate checksum -> duplicate_no_change, stays v1
        r_dup = self.client.post(
            "/api/ontologies/import",
            files={"file": ("studio_export.ttl", SAMPLE_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Studio Export"},
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(r_dup.json()["status"], "duplicate_no_change")
        self.assertEqual(r_dup.json()["version"], 1)

        # 3. Changed content -> v2, retains v1
        r_v2 = self.client.post(
            "/api/ontologies/import",
            files={"file": ("studio_export.ttl", SAMPLE_TTL_V2.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Studio Export"},
        )
        self.assertEqual(r_v2.status_code, 200)
        self.assertEqual(r_v2.json()["status"], "imported")
        self.assertEqual(r_v2.json()["version"], 2)

        versions = self.client.get(f"/api/ontologies/{ont_id}/versions").json()
        self.assertEqual([v["version"] for v in versions], [2, 1])

        # 4. Valid OWL/XML and JSON-LD uploads
        r_owl = self.client.post(
            "/api/ontologies/import",
            files={"file": ("sample.owl", SAMPLE_OWL_XML.encode("utf-8"), "application/rdf+xml")},
        )
        self.assertEqual(r_owl.status_code, 200)

        r_jld = self.client.post(
            "/api/ontologies/import",
            files={"file": ("sample.jsonld", SAMPLE_JSONLD.encode("utf-8"), "application/ld+json")},
        )
        self.assertEqual(r_jld.status_code, 200)

        # 5. Reject plain JSON, invalid RDF, empty file, unsupported extension
        self.assertEqual(
            self.client.post(
                "/api/ontologies/import",
                files={"file": ("plain.json", b'{"entities": []}', "application/json")},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/ontologies/import",
                files={"file": ("broken.ttl", b"@prefix broken :::", "text/turtle")},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/ontologies/import",
                files={"file": ("empty.ttl", b"   ", "text/turtle")},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/ontologies/import",
                files={"file": ("notes.txt", b"hello", "text/plain")},
            ).status_code,
            422,
        )

    def test_studio_sync_hmac_replay_idempotency_and_versioning(self) -> None:
        payload = {
            "source_project_id": "valeo-org-core",
            "ontology_name": "Valeo Organization Core",
            "ontology_iri": "https://example.org/ontology/test-studio",
            "description": "Synced from Studio",
            "format": "turtle",
            "filename": "valeo-org-core.ttl",
            "content": SAMPLE_TTL,
        }
        body_bytes = json.dumps(payload).encode("utf-8")

        # 1. Invalid signature -> 401
        bad_hdrs = self._signed_sync_headers(body_bytes, nonce="nonce-bad-sig-123456", secret="wrong-secret")
        self.assertEqual(self.client.post("/api/ontologies/sync", content=body_bytes, headers=bad_hdrs).status_code, 401)

        # 2. Expired timestamp -> 401
        old_ts = str(int(time.time()) - 900)
        exp_hdrs = self._signed_sync_headers(body_bytes, ts=old_ts, nonce="nonce-expired-123456")
        self.assertEqual(self.client.post("/api/ontologies/sync", content=body_bytes, headers=exp_hdrs).status_code, 401)

        # 3. Valid sync -> 200, v1, not auto-activated
        ok_hdrs = self._signed_sync_headers(body_bytes, nonce="nonce-valid-000001", idem_key="sync-evt-1")
        r_ok = self.client.post("/api/ontologies/sync", content=body_bytes, headers=ok_hdrs)
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["version"], 1)
        self.assertFalse(r_ok.json()["is_active"])

        # 4. Replay of exact same nonce -> 401
        self.assertEqual(self.client.post("/api/ontologies/sync", content=body_bytes, headers=ok_hdrs).status_code, 401)

        # 5. Idempotent retry (new nonce, same idempotency key & body) -> cached 200, still v1
        retry_hdrs = self._signed_sync_headers(body_bytes, nonce="nonce-valid-000002", idem_key="sync-evt-1")
        r_retry = self.client.post("/api/ontologies/sync", content=body_bytes, headers=retry_hdrs)
        self.assertEqual(r_retry.status_code, 200)
        self.assertEqual(r_retry.json()["version"], 1)

        # 6. Conflicting idempotency key with changed body -> 409
        payload_v2 = {**payload, "content": SAMPLE_TTL_V2}
        body_v2 = json.dumps(payload_v2).encode("utf-8")
        conflict_hdrs = self._signed_sync_headers(body_v2, nonce="nonce-valid-000003", idem_key="sync-evt-1")
        self.assertEqual(self.client.post("/api/ontologies/sync", content=body_v2, headers=conflict_hdrs).status_code, 409)

        # 7. New idempotency key with changed body -> v2
        v2_hdrs = self._signed_sync_headers(body_v2, nonce="nonce-valid-000004", idem_key="sync-evt-2")
        r_v2 = self.client.post("/api/ontologies/sync", content=body_v2, headers=v2_hdrs)
        self.assertEqual(r_v2.status_code, 200)
        self.assertEqual(r_v2.json()["version"], 2)

        # 8. Unconfigured sync secret fails closed with 503
        app_no_secret = create_app(
            session_db_path=Path(self.tmpdir.name) / "nosecret.db",
            ontology_storage_dir=self.storage_dir,
            ontology_sync_config=StudioSyncConfig(sync_secret=""),
        )
        c_no_secret = TestClient(app_no_secret)
        self.assertEqual(c_no_secret.post("/api/ontologies/sync", content=body_bytes, headers=v2_hdrs).status_code, 503)

    def test_library_listing_preview_download_activation_and_rbac(self) -> None:
        r_up = self.client.post(
            "/api/ontologies/import",
            files={"file": ("lib_test.ttl", SAMPLE_TTL.encode("utf-8"), "text/turtle")},
            data={"ontology_name": "Lib Test"},
        )
        ont_id = r_up.json()["ontology_id"]

        # List includes default + imported, with default active
        lib = self.client.get("/api/ontologies").json()
        self.assertEqual(lib["active_ontology_id"], DEFAULT_ONTOLOGY_ID)
        self.assertEqual(lib["total_ontologies"], 2)

        # Preview & Download
        prev = self.client.get(f"/api/ontologies/{ont_id}/preview").json()
        self.assertGreater(prev["triple_count"], 0)
        self.assertTrue(any("Sensor" in str(c) for c in prev["classes"]))
        dl = self.client.get(f"/api/ontologies/{ont_id}/download")
        self.assertEqual(dl.status_code, 200)
        self.assertIn(b"Front Radar", dl.content)

        # Default ontology cannot be deleted
        self.assertEqual(self.client.delete(f"/api/ontologies/{DEFAULT_ONTOLOGY_ID}").status_code, 409)

        # Activate imported ontology -> cannot delete while active -> deactivate restores default
        r_act = self.client.post(f"/api/ontologies/{ont_id}/activate")
        self.assertEqual(r_act.status_code, 200)
        self.assertTrue(r_act.json()["is_active"])
        self.assertEqual(self.client.delete(f"/api/ontologies/{ont_id}").status_code, 409)

        r_deact = self.client.post(f"/api/ontologies/{ont_id}/deactivate")
        self.assertEqual(r_deact.status_code, 200)
        self.assertEqual(r_deact.json()["ontology_id"], DEFAULT_ONTOLOGY_ID)
        self.assertEqual(self.client.delete(f"/api/ontologies/{ont_id}").status_code, 200)

        # RBAC: viewer denied import in OIDC mode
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
            session_db_path=Path(self.tmpdir.name) / "oidc_ont.db",
            auth_config=oidc_cfg,
            oidc_verifier=verifier,
            ontology_storage_dir=self.storage_dir,
        )
        c_oidc = TestClient(app_oidc)
        viewer_tok = jwt.encode(
            {"alg": "RS256", "typ": "JWT", "kid": "k1"},
            {"iss": issuer, "sub": "v1", "aud": audience, "exp": int(time.time()) + 300, "roles": ["viewer"]},
            rsa_key,
        )
        r_forbidden = c_oidc.post(
            "/api/ontologies/import",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            files={"file": ("v.ttl", SAMPLE_TTL.encode("utf-8"), "text/turtle")},
        )
        self.assertEqual(r_forbidden.status_code, 403)
