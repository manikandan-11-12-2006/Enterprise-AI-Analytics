"""Phase 12.1 regression tests for follow-up turn schema validation status propagation."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.cube import CubeClient, CubeConfig
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    ontology_lookup,
    query_cube,
    result_formatter,
    set_cube_client,
)
from tests.test_phase11_adk_cube_e2e import ALL_8_LIVE_META


def _make_fake_event(tool_name: str | None = None, tool_args: dict | None = None, tool_resp: dict | None = None, text: str | None = None):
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


class _ScriptedRunner:
    """Deterministic ADK Runner stand-in that emits real tool outputs per turn."""

    def __init__(self, script_fn) -> None:
        self._script_fn = script_fn

    async def run_async(self, user_id: str, session_id: str, new_message):
        question = new_message.parts[0].text
        for ev in self._script_fn(question):
            yield ev


class TestPhase121SchemaStatusPropagation(unittest.TestCase):
    def tearDown(self) -> None:
        set_cube_client(None)

    def _enable_live_mock_cube(self) -> None:
        full_8_meta = {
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

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=full_8_meta)
            if request.url.path == "/cubejs-api/v1/load":
                body = json.loads(request.content.decode("utf-8"))
                m0 = body["query"]["measures"][0]
                return httpx.Response(200, json={"data": [{m0: "1400"}]})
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

    def test_first_and_followup_live_turns_propagate_verified_status(self) -> None:
        self._enable_live_mock_cube()
        app = create_app()

        def script(question: str):
            if "production" in question.lower():
                ont = ontology_lookup("production")
                meta = cube_metadata_lookup(
                    measures=["Production.totalProductionQuantity"],
                    dimensions=["Production.plantName"],
                )
                q = query_cube(
                    measures=["Production.totalProductionQuantity"],
                    dimensions=["Production.plantName"],
                )
                fmt = result_formatter(q)
                return [
                    _make_fake_event("ontology_lookup", {"business_term": "production"}, ont),
                    _make_fake_event("cube_metadata_lookup", {}, meta),
                    _make_fake_event("query_cube", {}, q),
                    _make_fake_event("result_formatter", {}, fmt),
                    _make_fake_event(text="Production total is 1,400."),
                ]
            # Follow-up turn skips ontology_lookup and cube_metadata_lookup
            q = query_cube(
                measures=["Quality.totalDefectQuantity"],
                dimensions=["Quality.batchNumber"],
                segments=["Quality.criticalDefects"],
            )
            fmt = result_formatter(q)
            return [
                _make_fake_event("query_cube", {}, q),
                _make_fake_event("result_formatter", {}, fmt),
                _make_fake_event(text="Critical defects returned."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)

        # Turn 1: explicit ontology_lookup + cube_metadata_lookup + query_cube
        r1 = client.post("/api/chat", json={"message": "Show production by plant", "session_id": "s1"})
        self.assertEqual(r1.status_code, 200)
        d1 = r1.json()
        self.assertEqual(d1["cube_schema_validation_status"], "verified")
        self.assertIn("live_cube_core", d1["data_sources"])

        # Turn 2: follow-up skipping ontology_lookup and cube_metadata_lookup
        r2 = client.post("/api/chat", json={"message": "Show critical defects", "session_id": "s1"})
        self.assertEqual(r2.status_code, 200)
        d2 = r2.json()
        self.assertEqual(d2["cube_schema_validation_status"], "verified")
        self.assertIn("live_cube_core", d2["data_sources"])

    def test_unsupported_query_and_cube_unavailable_and_greeting_statuses(self) -> None:
        self._enable_live_mock_cube()
        app = create_app()

        def script(question: str):
            if "unsupported" in question:
                q = query_cube(measures=["FakeCube.fakeMeasure"])
                return [
                    _make_fake_event("query_cube", {}, q),
                    _make_fake_event(text="Unsupported member rejected."),
                ]
            if "greeting" in question:
                return [_make_fake_event(text="Hello! How can I help?")]
            # Unavailable Cube Core
            q = query_cube(measures=["Production.totalProductionQuantity"])
            return [
                _make_fake_event("query_cube", {}, q),
                _make_fake_event(text="Cube Core is unavailable."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)

        # Unsupported query -> rejected (never verified)
        r_unsup = client.post("/api/chat", json={"message": "unsupported query"})
        self.assertEqual(r_unsup.status_code, 200)
        self.assertEqual(r_unsup.json()["cube_schema_validation_status"], "rejected")

        # Pure greeting -> not_validated (never verified)
        r_greet = client.post("/api/chat", json={"message": "greeting"})
        self.assertEqual(r_greet.status_code, 200)
        self.assertEqual(r_greet.json()["cube_schema_validation_status"], "not_validated")

        # Cube Core unavailable -> error (no silent synthetic fallback)
        def down_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "down"})

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(config=cfg, http_client=httpx.Client(transport=httpx.MockTransport(down_handler)))
        )
        r_down = client.post("/api/chat", json={"message": "run query"})
        self.assertEqual(r_down.status_code, 200)
        d_down = r_down.json()
        self.assertEqual(d_down["cube_schema_validation_status"], "error")
        self.assertNotIn("synthetic_cube_core", d_down["data_sources"])

    def test_synthetic_execution_reports_pending_and_synthetic_source(self) -> None:
        set_cube_client(None)
        app = create_app()

        def script(question: str):
            q = query_cube(measures=["Orders.totalRevenue"], dimensions=["Orders.orderMonth"])
            fmt = result_formatter(q)
            return [
                _make_fake_event("query_cube", {}, q),
                _make_fake_event("result_formatter", {}, fmt),
                _make_fake_event(text="Synthetic Orders revenue."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "monthly revenue"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["cube_schema_validation_status"], "pending")
        self.assertIn("synthetic_cube_core", data["data_sources"])


if __name__ == "__main__":
    unittest.main()
