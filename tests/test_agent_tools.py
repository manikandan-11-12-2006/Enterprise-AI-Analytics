"""Unit tests for enterprise_analytics_agent and its custom tools."""

from __future__ import annotations

import unittest

from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    mock_ontology_lookup,
    ontology_lookup,
    query_cube,
    result_formatter,
)


class TestEnterpriseAnalyticsAgent(unittest.TestCase):
    def test_agent_configuration(self) -> None:
        self.assertEqual(root_agent.name, "enterprise_analytics_agent")
        self.assertEqual(len(root_agent.tools), 4)

    def test_total_revenue_workflow(self) -> None:
        ont = ontology_lookup("total revenue")
        self.assertTrue(ont["found"])
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"])
        self.assertTrue(meta["valid"])
        res = query_cube(measures=["Orders.totalRevenue"])
        self.assertEqual(res["status"], "success")
        self.assertTrue(res["authorized"])
        self.assertEqual(res["row_count"], 1)
        fmt = result_formatter(res)
        self.assertEqual(fmt["chart_type"], "kpi")
        self.assertGreater(fmt["chart_data"]["kpi"]["value"], 0)

    def test_monthly_revenue_workflow(self) -> None:
        res = query_cube(
            measures=["Orders.totalRevenue"],
            dimensions=["Orders.orderMonth"],
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["row_count"], 4)
        fmt = result_formatter(res)
        self.assertEqual(fmt["chart_type"], "line")
        self.assertEqual(fmt["chart_data"]["labels"], ["2026-01", "2026-02", "2026-03", "2026-04"])

    def test_highest_sales_product(self) -> None:
        res = query_cube(
            measures=["Orders.totalRevenue"],
            dimensions=["Orders.productName"],
            order_by_measure="Orders.totalRevenue",
            descending=True,
            limit=1,
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["row_count"], 1)
        self.assertEqual(res["rows"][0]["Orders.productName"], "Apex Cloud Suite")

    def test_revenue_by_region(self) -> None:
        res = query_cube(
            measures=["Orders.totalRevenue"],
            dimensions=["Orders.region"],
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["row_count"], 4)
        fmt = result_formatter(res)
        self.assertEqual(fmt["chart_type"], "bar")

    def test_unsupported_metric_rejected(self) -> None:
        ont = ontology_lookup("profit margin")
        self.assertFalse(ont["found"])
        meta = cube_metadata_lookup(measures=["Orders.profitMargin"])
        self.assertFalse(meta["valid"])
        res = query_cube(measures=["Orders.profitMargin"])
        self.assertEqual(res["status"], "rejected")
        self.assertEqual(res["error_code"], "UNSUPPORTED_MEMBERS")

    def test_backend_authorization_enforced(self) -> None:
        from enterprise_analytics_agent.tools import reset_backend_user_id, set_backend_user_id

        tok = set_backend_user_id("viewer_user")
        try:
            res = query_cube(
                measures=["Orders.totalRevenue"],
                dimensions=["Orders.productName"],
                user_role="analyst",  # Spoofed caller role must be ignored
            )
            self.assertEqual(res["status"], "forbidden")
            self.assertFalse(res["authorized"])
            self.assertEqual(res["error_code"], "AUTHORIZATION_DENIED")
        finally:
            reset_backend_user_id(tok)

    def test_real_ontology_lookup_business_terms_and_cube_mappings(self) -> None:
        for term, expected_cube in [
            ("total revenue", "Finance"),
            ("production cost", "Finance"),
            ("validation test", "ADASValidation"),
            ("defect rate", "Quality"),
            ("warranty claim", "Warranty"),
            ("defect", "Quality"),
        ]:
            ont = ontology_lookup(term)
            self.assertTrue(ont["found"], f"Expected match for {term}")
            self.assertEqual(ont["source"], "rdflib_ontology")
            self.assertEqual(ont["cube_schema_validation_status"], "pending")
            cubes = {m.get("cube_name") for m in ont["matches"] if m.get("cube_name")}
            self.assertIn(expected_cube, cubes, f"Expected cube {expected_cube} for {term}")
            # Verify ontology facts vs proposed Cube mapping separation
            first = ont["matches"][0]
            self.assertIn("ontology_facts", first)
            self.assertIn("proposed_cube_mapping", first)
            self.assertTrue(
                first["ontology_facts"]["uri"].startswith(
                    "https://example.org/ontology/automotive-enterprise-intelligence#"
                )
            )

    def test_real_ontology_lookup_cross_domain_traceability(self) -> None:
        for query_term in ["AEB", "ACC", "manufacturing batches", "defects", "suppliers"]:
            ont = ontology_lookup(query_term, include_traceability=True)
            self.assertTrue(ont["found"], f"Expected match for {query_term}")
            self.assertEqual(ont["cube_schema_validation_status"], "pending")
            trace = ont["cross_domain_trace"]
            self.assertIsNotNone(trace)
            self.assertGreaterEqual(len(trace["sparql_trace_rows"]), 1)

        aeb_ont = ontology_lookup("AEB", include_traceability=True)
        aeb_trace = aeb_ont["cross_domain_trace"]
        self.assertGreaterEqual(len(aeb_trace["sparql_trace_rows"]), 2)
        self.assertIn("graph_trace", aeb_trace)
        self.assertIn("WarrantyClaim", aeb_trace["graph_trace"]["types_reached"])
        self.assertIn("ValidationTest", aeb_trace["graph_trace"]["types_reached"])

    def test_mock_ontology_lookup_preserved(self) -> None:
        hit = mock_ontology_lookup("total revenue")
        self.assertTrue(hit["found"])
        self.assertEqual(hit["matches"][0]["concept_key"], "revenue")
        miss = mock_ontology_lookup("profit margin")
        self.assertFalse(miss["found"])

    def test_cube_metadata_lookup_reports_pending_live_validation(self) -> None:
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"])
        self.assertTrue(meta["valid"])
        self.assertEqual(meta["cube_schema_validation_status"], "pending")
        self.assertEqual(meta["execution_backend"], "synthetic_cube_core")
        self.assertEqual(
            set(meta["ontology_cubes"]),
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
        self.assertIn("proposed_ontology_catalog", meta)

    def test_rdflib_graph_lazy_loading_and_caching(self) -> None:
        from enterprise_analytics_agent.tools import _get_real_ontology_components

        c1, s1, m1 = _get_real_ontology_components()
        c2, s2, m2 = _get_real_ontology_components()
        self.assertIs(c1.graph, c2.graph)
        self.assertIs(s1, s2)
        self.assertIs(m1, m2)


if __name__ == "__main__":
    unittest.main()
