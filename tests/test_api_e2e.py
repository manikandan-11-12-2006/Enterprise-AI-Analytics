"""End-to-end tests for the FastAPI backend, ADK tool pipeline, and 10 NL scenarios."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from backend.api import app
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    ontology_lookup,
    query_cube,
    result_formatter,
)


class TestApiAndEndToEndWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_health_and_ontology_summary_endpoints(self) -> None:
        health_resp = self.client.get("/api/health")
        self.assertEqual(health_resp.status_code, 200)
        health = health_resp.json()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["agent_name"], "enterprise_analytics_agent")
        self.assertEqual(health["cube_schema_validation_status"], "pending")
        self.assertEqual(health["execution_backend"], "synthetic_cube_core")
        self.assertEqual(health["ontology"]["triple_count"], 1071)

        summary_resp = self.client.get("/api/ontology/summary")
        self.assertEqual(summary_resp.status_code, 200)
        summary = summary_resp.json()
        self.assertEqual(summary["cube_catalog"]["cube_schema_validation_status"], "pending")
        self.assertEqual(
            set(summary["cube_catalog"]["cubes"].keys()),
            {
                "Product",
                "Sales",
                "Quality",
                "Production",
                "Finance",
                "Supplier",
                "ADASValidation",
                "Warranty",
            },
        )

    def test_chat_rejects_empty_message(self) -> None:
        resp = self.client.post("/api/chat", json={"message": "   "})
        self.assertEqual(resp.status_code, 400)

    def test_ten_natural_language_scenarios_grounding_and_cube_accuracy(self) -> None:
        # 1. Which ADAS products are available?
        q1 = ontology_lookup("ADASProduct")
        self.assertTrue(q1["found"])
        q1_names = {m["name"] for m in q1["matches"]}
        self.assertIn("ADASProduct", q1_names)

        # 2. Which sensors are used by AEB?
        q2 = ontology_lookup("AEB_Feature")
        self.assertTrue(q2["found"])
        aeb_rels = q2["matches"][0]["ontology_facts"]["relationships"]
        self.assertTrue(
            any(
                r["predicate"].endswith("#usesSensor") and r["target"].endswith("#Front_Camera")
                for r in aeb_rels
            )
        )

        # 3. Which supplier provides Front Camera?
        q3 = ontology_lookup("Front_Camera")
        self.assertTrue(q3["found"])
        cam_rels = q3["matches"][0]["ontology_facts"]["relationships"]
        self.assertTrue(
            any(
                r["predicate"].endswith("#suppliedBy") and r["target"].endswith("#Supplier_A")
                for r in cam_rels
            )
        )

        # 4. Which validation test is connected to AEB?
        self.assertTrue(
            any(
                r["predicate"].endswith("#validatedBy") and r["target"].endswith("#TC_AEB_001")
                for r in aeb_rels
            )
        )

        # 5. Trace the AEB manufacturing batch to its warranty claim.
        q5 = ontology_lookup("Batch_AEB_2026_01", include_traceability=True)
        self.assertTrue(q5["found"])
        trace_rows = q5["cross_domain_trace"]["sparql_trace_rows"]
        self.assertGreaterEqual(len(trace_rows), 2)
        self.assertTrue(
            any(r.get("warrantyClaim", "").endswith("#WC_2026_7001") for r in trace_rows)
        )

        # 6. What Cube mappings are available?
        q6 = cube_metadata_lookup()
        self.assertTrue(q6["valid"])
        self.assertEqual(q6["cube_schema_validation_status"], "pending")
        self.assertEqual(len(q6["ontology_cubes"]), 8)

        # 7. Which dimensions belong to the Production Cube?
        prod_dims = q6["proposed_ontology_catalog"]["Production"]["dimensions"]
        self.assertTrue(
            {
                "Production.plantName",
                "Production.productionLineID",
                "Production.plantID",
                "Production.productionDate",
                "Production.productionStatus",
            }.issubset(set(prod_dims.keys()))
        )

        # 8. Which measures are mapped to the Finance Cube?
        fin_measures = q6["proposed_ontology_catalog"]["Finance"]["measures"]
        self.assertEqual(
            set(fin_measures.keys()),
            {
                "Finance.totalProductionCost",
                "Finance.totalRevenueAmount",
                "Finance.totalMaterialCost",
            },
        )

        # 9. Which supplier is associated with Sensor Misalignment?
        q9 = ontology_lookup("Sensor_Misalignment", include_traceability=True)
        self.assertTrue(q9["found"])
        q9_rows = q9["cross_domain_trace"]["sparql_trace_rows"]
        self.assertTrue(any(r.get("supplier", "").endswith("#Supplier_A") for r in q9_rows))

        # 10. Unsupported concept such as profit margin is rejected without fabricating metrics.
        q10 = ontology_lookup("profit margin")
        self.assertFalse(q10["found"])
        self.assertEqual(q10["matches"], [])

        # Synthetic Cube execution remains clearly labeled
        syn = query_cube(measures=["Orders.totalRevenue"], dimensions=["Orders.orderMonth"])
        self.assertEqual(syn["status"], "success")
        self.assertEqual(syn["data_source"], "synthetic_cube_core")
        fmt = result_formatter(syn)
        self.assertEqual(fmt["chart_type"], "line")


if __name__ == "__main__":
    unittest.main()
