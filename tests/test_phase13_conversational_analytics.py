"""Phase 13 tests: follow-up context, comparative analytics, cross-domain reasoning, evidence, and session reliability."""

from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.cube import CubeClient, CubeConfig
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import (
    get_backend_user_id,
    ontology_lookup,
    query_cube,
    result_formatter,
    set_cube_client,
)


def _fake_event(tool_name=None, tool_args=None, tool_resp=None, text=None):
    parts = []
    if tool_name is not None:
        parts.append(
            SimpleNamespace(
                function_call=SimpleNamespace(name=tool_name, args=tool_args or {}),
                function_response=SimpleNamespace(name=tool_name, response=tool_resp or {}),
                text=None,
            )
        )
    if text is not None:
        parts.append(SimpleNamespace(function_call=None, function_response=None, text=text))
    return SimpleNamespace(
        author=root_agent.name,
        content=SimpleNamespace(parts=parts),
        is_final_response=lambda: text is not None,
    )


FULL_8_META = {
    "cubes": [
        {
            "name": "Product",
            "measures": [{"name": "Product.productCount", "type": "count"}],
            "dimensions": [
                {"name": "Product.productID", "type": "string"},
                {"name": "Product.productName", "type": "string"},
                {"name": "Product.productCategory", "type": "string"},
            ],
            "segments": [],
        },
        {
            "name": "Production",
            "measures": [
                {"name": "Production.totalProductionQuantity", "type": "sum"},
                {"name": "Production.batchCount", "type": "count"},
            ],
            "dimensions": [
                {"name": "Production.plantName", "type": "string"},
                {"name": "Production.productionLineID", "type": "string"},
                {"name": "Production.plantID", "type": "string"},
                {"name": "Production.productionDate", "type": "time"},
                {"name": "Production.productionStatus", "type": "string"},
            ],
            "segments": [],
        },
        {
            "name": "Quality",
            "measures": [
                {"name": "Quality.totalDefectQuantity", "type": "sum"},
                {"name": "Quality.avgDefectRate", "type": "avg"},
            ],
            "dimensions": [
                {"name": "Quality.batchNumber", "type": "string"},
                {"name": "Quality.defectType", "type": "string"},
                {"name": "Quality.inspectionDate", "type": "time"},
            ],
            "segments": [{"name": "Quality.criticalDefects"}],
        },
        {
            "name": "Finance",
            "measures": [
                {"name": "Finance.totalProductionCost", "type": "sum"},
                {"name": "Finance.totalRevenueAmount", "type": "sum"},
                {"name": "Finance.totalMaterialCost", "type": "sum"},
            ],
            "dimensions": [{"name": "Finance.currency", "type": "string"}],
            "segments": [],
        },
        {
            "name": "Sales",
            "measures": [{"name": "Sales.orderCount", "type": "count"}],
            "dimensions": [{"name": "Sales.customerName", "type": "string"}],
            "segments": [],
        },
        {
            "name": "Supplier",
            "measures": [{"name": "Supplier.supplierCount", "type": "count"}],
            "dimensions": [{"name": "Supplier.supplierName", "type": "string"}],
            "segments": [],
        },
        {
            "name": "ADASValidation",
            "measures": [
                {"name": "ADASValidation.testCount", "type": "count"},
                {"name": "ADASValidation.passedTestCount", "type": "count"},
            ],
            "dimensions": [
                {"name": "ADASValidation.testStatus", "type": "string"},
                {"name": "ADASValidation.testDate", "type": "time"},
            ],
            "segments": [],
        },
        {
            "name": "Warranty",
            "measures": [
                {"name": "Warranty.totalWarrantyAmount", "type": "sum"},
                {"name": "Warranty.claimCount", "type": "count"},
            ],
            "dimensions": [
                {"name": "Warranty.claimStatus", "type": "string"},
                {"name": "Warranty.claimDate", "type": "time"},
            ],
            "segments": [],
        },
    ]
}


class TestPhase13ConversationalAnalytics(unittest.TestCase):
    def tearDown(self) -> None:
        set_cube_client(None)

    def _enable_live_mock_cube(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=FULL_8_META)
            if request.url.path == "/cubejs-api/v1/load":
                q = json.loads(request.content.decode("utf-8"))["query"]
                flts = q.get("filters", [])
                if flts and flts[0].get("values") == ["Chennai Plant"]:
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"}
                            ]
                        },
                    )
                if flts and flts[0].get("values") == ["Chennai Plant", "Pune Plant"]:
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"},
                                {"Production.plantName": "Pune Plant", "Production.totalProductionQuantity": "740"},
                            ]
                        },
                    )
                m0 = q["measures"][0]
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"Production.plantName": "Chennai Plant", m0: "1400"},
                            {"Production.plantName": "Pune Plant", m0: "740"},
                            {"Production.plantName": "Stuttgart Plant", m0: "260"},
                        ]
                    },
                )
            return httpx.Response(404)

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(config=cfg, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        )

    def test_followup_context_filter_refinement_replacement_and_topic_reset(self) -> None:
        self._enable_live_mock_cube()
        app = create_app()
        received_prompts: list[str] = []

        class _Runner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                txt = new_message.parts[0].text
                received_prompts.append(txt)
                if "only chennai" in txt.lower():
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                        filters=[{"member": "Production.plantName", "operator": "equals", "values": ["Chennai Plant"]}],
                    )
                elif "compare it with pune" in txt.lower():
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                        filters=[{"member": "Production.plantName", "operator": "equals", "values": ["Chennai Plant", "Pune Plant"]}],
                    )
                elif "warranty" in txt.lower():
                    q = query_cube(
                        measures=["Warranty.totalWarrantyAmount"],
                        dimensions=["Warranty.claimStatus"],
                    )
                else:
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                    )
                fmt = result_formatter(q)
                yield _fake_event("query_cube", {}, q)
                yield _fake_event("result_formatter", {}, fmt)
                yield _fake_event(text="Done.")

        app.state.runner = _Runner()
        client = TestClient(app)

        # Turn 1: Production by plant
        r1 = client.post("/api/chat", json={"message": "Show production quantity by plant.", "session_id": "s-follow"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["analytical_context"]["filters"], [])

        # Turn 2: Filter refinement -> Chennai Plant
        r2 = client.post("/api/chat", json={"message": "Now show only Chennai.", "session_id": "s-follow"})
        self.assertEqual(r2.status_code, 200)
        self.assertIn("[SESSION ANALYTICAL CONTEXT", received_prompts[1])
        self.assertEqual(
            r2.json()["analytical_context"]["filters"][0]["values"],
            ["Chennai Plant"],
        )

        # Turn 3: Filter replacement -> Chennai Plant & Pune Plant (no stale single-plant filter)
        r3 = client.post("/api/chat", json={"message": "Compare it with Pune.", "session_id": "s-follow"})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(
            r3.json()["analytical_context"]["filters"][0]["values"],
            ["Chennai Plant", "Pune Plant"],
        )
        self.assertEqual(
            r3.json()["formatted_result"]["comparison"]["entity_comparison"]["absolute_difference"],
            660.0,
        )

        # Turn 4: Topic reset -> Warranty
        r4 = client.post("/api/chat", json={"message": "Show warranty claims by status.", "session_id": "s-follow"})
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json()["analytical_context"]["measures"], ["Warranty.totalWarrantyAmount"])
        self.assertEqual(r4.json()["analytical_context"]["filters"], [])

    def test_comparative_analytics_deltas_zero_denominator_nulls_and_units(self) -> None:
        # 1. Multi-measure compatible currency comparison + negative/decimal handling
        fin_fmt = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {
                    "measures": ["Finance.totalRevenueAmount", "Finance.totalProductionCost"],
                    "dimensions": ["Product.productName"],
                },
                "rows": [
                    {"Product.productName": "AEB System", "Finance.totalRevenueAmount": "456000.50", "Finance.totalProductionCost": "244000.00"},
                    {"Product.productName": "Prototype X", "Finance.totalRevenueAmount": "-1000.00", "Finance.totalProductionCost": "0"},
                ],
            }
        )
        comp = fin_fmt["comparison"]
        self.assertTrue(comp["measure_comparison"]["units_compatible"])
        row0 = comp["measure_comparison"]["rows"][0]
        self.assertEqual(row0["absolute_difference"], 212000.5)
        self.assertAlmostEqual(row0["percentage_difference"], 86.89, places=2)
        # Zero denominator handled safely
        row1 = comp["measure_comparison"]["rows"][1]
        self.assertIsNone(row1["percentage_difference"])

        # 2. Zero denominator in entity comparison
        zero_ent = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {"measures": ["Quality.totalDefectQuantity"], "dimensions": ["Quality.batchNumber"]},
                "rows": [
                    {"Quality.batchNumber": "B1", "Quality.totalDefectQuantity": "12"},
                    {"Quality.batchNumber": "B2", "Quality.totalDefectQuantity": "0"},
                    {"Quality.batchNumber": "B3", "Quality.totalDefectQuantity": None},
                ],
            }
        )
        ent = zero_ent["comparison"]["entity_comparison"]
        self.assertEqual(ent["absolute_difference"], 12.0)
        self.assertIsNone(ent["percentage_difference"])
        self.assertIsNotNone(ent["zero_denominator_note"])

        # 3. Incompatible units (percent vs count) -> side-by-side only, no misleading ratio
        incompat = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {
                    "measures": ["Quality.avgDefectRate", "Quality.totalDefectQuantity"],
                    "dimensions": ["Quality.batchNumber"],
                },
                "rows": [
                    {"Quality.batchNumber": "B1", "Quality.avgDefectRate": "2.4", "Quality.totalDefectQuantity": "12"},
                ],
            }
        )
        self.assertFalse(incompat["comparison"]["measure_comparison"]["units_compatible"])
        self.assertIn("Side-by-side only", incompat["comparison"]["measure_comparison"]["unit_compatibility_note"])

        # 4. Empty rows -> insufficient evidence / chart_type none
        empty_fmt = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {"measures": ["Warranty.totalWarrantyAmount"], "dimensions": []},
                "rows": [],
            }
        )
        self.assertEqual(empty_fmt["chart_type"], "none")
        self.assertIsNone(empty_fmt.get("comparison"))

    def test_ontology_traceability_filtering_and_cube_join_boundaries(self) -> None:
        w = ontology_lookup("warranty claim")
        self.assertTrue(w["found"])
        trace = w["cross_domain_trace"]
        self.assertGreaterEqual(trace["sparql_trace_count"], 1)
        self.assertTrue(
            any(r.get("warrantyClaim", "").endswith("#WC_2026_7001") for r in trace["sparql_trace_rows"])
        )
        boundaries = trace["cube_join_boundaries"]
        self.assertIn("Production <-> Quality (on batchNumber)", boundaries["verified_cube_joins"])
        self.assertTrue(
            any("Supplier" in rel for rel in boundaries["ontology_only_relationships"])
        )

        sup = ontology_lookup("suppliers")
        self.assertTrue(sup["found"])
        self.assertIn("cross_domain_trace", sup)

    def test_session_concurrency_isolation_contextvar_and_error_recovery(self) -> None:
        self._enable_live_mock_cube()
        app = create_app()
        in_flight: dict[tuple[str, str], int] = {}
        max_overlap: dict[tuple[str, str], int] = {}
        observed_users: list[str] = []

        class _ConcurrencyRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                observed_users.append(get_backend_user_id())
                key = (user_id, session_id)
                in_flight[key] = in_flight.get(key, 0) + 1
                max_overlap[key] = max(max_overlap.get(key, 0), in_flight[key])
                try:
                    await asyncio.sleep(0.03)
                    txt = new_message.parts[0].text
                    if "raise_429" in txt:
                        raise RuntimeError("429 ResourceExhausted")
                    if "raise_502" in txt:
                        raise ValueError("unexpected failure")
                    ont = ontology_lookup("production")
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                    )
                    fmt = result_formatter(q)
                    yield _fake_event("ontology_lookup", {}, ont)
                    yield _fake_event("query_cube", {}, q)
                    yield _fake_event("result_formatter", {}, fmt)
                    yield _fake_event(text="OK")
                finally:
                    in_flight[key] -= 1

        app.state.runner = _ConcurrencyRunner()

        async def run_concurrent_checks() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                # Same session concurrent requests -> must be serialized (max_overlap == 1)
                r1, r2 = await asyncio.gather(
                    ac.post("/api/chat", json={"message": "q1", "session_id": "same-s", "user_id": "default_user"}),
                    ac.post("/api/chat", json={"message": "q2", "session_id": "same-s", "user_id": "default_user"}),
                )
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(max_overlap[("default_user", "same-s")], 1)

                # Different session isolation (frontend-supplied user_id is ignored in disabled mode)
                r_other = await ac.post(
                    "/api/chat",
                    json={"message": "q3", "session_id": "other-s", "user_id": "viewer_user"},
                )
                self.assertEqual(r_other.status_code, 200)
                self.assertEqual(r_other.json()["user_id"], "default_user")
                self.assertEqual(r_other.json()["evidence"]["cubes"], ["Production"])
                self.assertEqual(r_other.json()["evidence"]["row_count"], 3)

                # Error recovery (429 & 502) preserves prior successful analytical_context
                prior_ctx = dict(app.state.analytical_contexts[("default_user", "same-s")])
                r429 = await ac.post(
                    "/api/chat",
                    json={"message": "raise_429", "session_id": "same-s", "user_id": "default_user"},
                )
                self.assertEqual(r429.status_code, 429)
                r502 = await ac.post(
                    "/api/chat",
                    json={"message": "raise_502", "session_id": "same-s", "user_id": "default_user"},
                )
                self.assertEqual(r502.status_code, 502)
                self.assertEqual(app.state.analytical_contexts[("default_user", "same-s")], prior_ctx)

        asyncio.run(run_concurrent_checks())
        # ContextVar reset after every request (including exceptions)
        self.assertEqual(get_backend_user_id(), "default_user")
        self.assertEqual(set(observed_users), {"default_user"})


if __name__ == "__main__":
    unittest.main()
