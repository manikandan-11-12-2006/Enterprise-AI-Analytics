"""Phase 14.1 concurrency hardening tests for RDFLib/SPARQL, shared singleton, and FastAPI."""

from __future__ import annotations

import concurrent.futures
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.ontology import (
    DEFAULT_ONTOLOGY_PATH,
    OntologyQueryService,
    load_ontology,
    reset_shared_ontology_connector,
)
from enterprise_analytics_agent.tools import (
    _ONTOLOGY_CACHE,
    _ONTOLOGY_CACHE_LOCK,
    _get_real_ontology_components,
)


class TestPhase14ConcurrencyHardening(unittest.TestCase):
    def test_a_concurrent_health_and_ontology_summary_requests(self) -> None:
        app = create_app()
        client = TestClient(app)

        def call_endpoint(idx: int) -> tuple[int, dict]:
            path = "/api/health" if idx % 2 == 0 else "/api/ontology/summary"
            resp = client.get(path)
            return resp.status_code, resp.json()

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(call_endpoint, range(24)))

        self.assertEqual(len(results), 24)
        for status_code, payload in results:
            self.assertEqual(status_code, 200)
            if "ontology" in payload:
                self.assertEqual(payload["ontology"]["status"], "ok")
                self.assertEqual(payload["ontology"]["triple_count"], 1071)
            else:
                self.assertEqual(payload["cube_catalog"]["cube_count"], 8)

    def test_b_concurrent_sparql_across_multiple_graphs_and_services(self) -> None:
        # Create multiple independent Graph & OntologyQueryService instances
        graphs = [load_ontology(DEFAULT_ONTOLOGY_PATH).graph for _ in range(4)]
        services = [OntologyQueryService(g) for g in graphs]

        def run_queries(idx: int) -> tuple[int, str, int]:
            qs = services[idx % len(services)]
            c_rows = qs.search_concepts("revenue")
            d_info = qs.get_individual_details("Batch_AEB_2026_01")
            t_rows = qs.query_manufacturing_to_warranty_trace("AEB")
            return len(c_rows), d_info["name"], len(t_rows)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(run_queries, range(24)))

        self.assertEqual(len(outcomes), 24)
        for c_cnt, name, t_cnt in outcomes:
            self.assertGreaterEqual(c_cnt, 1)
            self.assertEqual(name, "Batch_AEB_2026_01")
            self.assertEqual(t_cnt, 2)

    def test_c_cold_start_singleton_race_produces_one_connector(self) -> None:
        reset_shared_ontology_connector()
        with _ONTOLOGY_CACHE_LOCK:
            _ONTOLOGY_CACHE.clear()

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: _get_real_ontology_components(), range(16)))

        first_conn, first_svc, first_mapper = results[0]
        for conn, svc, mapper in results[1:]:
            self.assertIs(conn, first_conn)
            self.assertIs(conn.graph, first_conn.graph)
            self.assertIs(svc, first_svc)
            self.assertIs(mapper, first_mapper)

    def test_d_cached_static_metadata_and_dynamic_live_cube_health(self) -> None:
        app = create_app()
        client = TestClient(app)

        r1 = client.get("/api/health").json()
        r2 = client.get("/api/health").json()
        self.assertEqual(r1["ontology"], r2["ontology"])

        s1 = client.get("/api/ontology/summary").json()
        s2 = client.get("/api/ontology/summary").json()
        self.assertEqual(s1["cube_catalog"], s2["cube_catalog"])

        # Verify live Cube connectivity is NEVER cached as permanently healthy
        with patch.dict(
            os.environ,
            {
                "CUBE_EXECUTION_MODE": "live",
                "CUBE_API_URL": "http://127.0.0.1:59999",
                "CUBE_API_SECRET": "test-secret",
                "CUBE_TIMEOUT_SECONDS": "1.0",
            },
        ):
            r_down = client.get("/api/health").json()
            self.assertEqual(r_down["cube_execution_mode"], "live")
            self.assertEqual(r_down["cube_connectivity"], "unavailable")
            self.assertEqual(r_down["cube_schema_validation_status"], "error")
            # Static ontology remains ok
            self.assertEqual(r_down["ontology"]["status"], "ok")

    def test_e_sparql_lock_released_after_exception(self) -> None:
        qs = OntologyQueryService(load_ontology(DEFAULT_ONTOLOGY_PATH).graph)
        with self.assertRaises(Exception):
            qs.run_sparql("SELECT ?x WHERE { INVALID SYNTAX !!!")

        # Subsequent query must acquire the lock and succeed
        rows = qs.search_concepts("AEB")
        self.assertGreaterEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
