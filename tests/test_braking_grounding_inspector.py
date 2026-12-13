"""Phase 7 regression tests for ontology grounding, SPARQL literals, and inspector metadata."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.ontology import get_shared_ontology_connector, set_shared_ontology_source
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import ontology_lookup

_BRAKING_TTL = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "ontologies"
    / "imported"
    / "valeo-braking-system-fault-diagnosis-ontology"
    / "versions"
    / "v1"
    / "normalized.ttl"
)


def _make_fake_event(
    tool_name: str | None = None,
    tool_args: dict | None = None,
    tool_resp: dict | None = None,
    text: str | None = None,
):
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
    def __init__(self, script_fn) -> None:
        self._script_fn = script_fn

    async def run_async(self, user_id: str, session_id: str, new_message):
        question = new_message.parts[0].text
        for ev in self._script_fn(question):
            yield ev


@unittest.skipUnless(_BRAKING_TTL.exists(), "Braking_System_001 normalized.ttl not present")
class TestBrakingGroundingInspector(unittest.TestCase):
    def setUp(self) -> None:
        set_shared_ontology_source(_BRAKING_TTL, "turtle")
        self.connector = get_shared_ontology_connector()

    def tearDown(self) -> None:
        set_shared_ontology_source(None, "turtle")

    def test_1_simple_ontology_lookup(self) -> None:
        res = ontology_lookup("Brake_Pedal")
        self.assertTrue(res["found"])
        names = {m["name"] for m in res["matches"]}
        self.assertIn("Brake_Pedal", names)
        self.assertIn("resolve_business_term", res["sparql_queries_executed"])

    def test_2_multihop_component_relationship_lookup(self) -> None:
        res = ontology_lookup("Braking_System_001", include_traceability=True)
        self.assertTrue(res["found"])
        gt = res["cross_domain_trace"]["graph_trace"]
        self.assertIsNotNone(gt)
        self.assertGreater(gt["node_count"], 10)
        self.assertGreater(gt["edge_count"], 20)
        node_names = {n["name"] for n in gt["nodes"]}
        self.assertIn("ABS_ECU", node_names)
        self.assertIn("Brake_Pressure_Sensor", node_names)
        self.assertIn("trace_cross_domain_chain", res["sparql_queries_executed"])

    def test_3_diagnostic_code_mapping(self) -> None:
        res = ontology_lookup("SIM_LOW_BRAKE_PRESSURE")
        self.assertTrue(res["found"])
        match = next(m for m in res["matches"] if m["name"] == "SIM_LOW_BRAKE_PRESSURE")
        self.assertEqual(
            match["data_properties"].get("diagnosticCodeValue"),
            "SIM_LOW_BRAKE_PRESSURE",
        )

    def test_4_fault_hypothesis_retrieval(self) -> None:
        res = ontology_lookup("Hypothesis_Hydraulic_Pressure_Loss", include_traceability=True)
        self.assertTrue(res["found"])
        match = next(
            m for m in res["matches"] if m["name"] == "Hypothesis_Hydraulic_Pressure_Loss"
        )
        self.assertEqual(
            match["data_properties"].get("inspectionStatus"),
            "Inspection_Required_Not_Confirmed",
        )
        self.assertEqual(match["data_properties"].get("hypothesisConfidence"), "0.78")
        gt = res["cross_domain_trace"]["graph_trace"]
        preds = {(e["predicate"], e["target_name"]) for e in gt["edges"]}
        self.assertIn(("supportedBy", "Reading_Brake_Pressure"), preds)
        self.assertIn(("requiresInspection", "Master_Cylinder"), preds)

    def test_5_sensor_evidence_retrieval(self) -> None:
        res = ontology_lookup("Reading_Brake_Pressure")
        self.assertTrue(res["found"])
        match = next(m for m in res["matches"] if m["name"] == "Reading_Brake_Pressure")
        self.assertEqual(match["data_properties"].get("brakePressure"), "5")

    def test_6_complex_fault_diagnosis_and_inspector_metadata(self) -> None:
        app = create_app()

        def script(question: str):
            ont_sys = ontology_lookup("Braking_System_001", include_traceability=True)
            ont_scen = ontology_lookup("Scenario_Brake_Response_Failure_001", include_traceability=True)
            return [
                _make_fake_event(
                    "ontology_lookup",
                    {"business_term": "Braking_System_001", "include_traceability": True},
                    ont_sys,
                ),
                _make_fake_event(
                    "ontology_lookup",
                    {"business_term": "Scenario_Brake_Response_Failure_001", "include_traceability": True},
                    ont_scen,
                ),
                _make_fake_event(text="Candidate hypotheses require physical inspection."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Diagnose Scenario_Brake_Response_Failure_001"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["data_sources"])
        self.assertTrue(data["data_sources"][0].startswith("rdflib_ontology ("))
        ev = data["evidence"]
        self.assertEqual(ev["tool_execution_status"], "executed")
        self.assertGreater(ev["retrieval_result_count"], 0)
        self.assertGreater(ev["ontology_trace_count"], 0)
        self.assertIn("resolve_business_term", ev["sparql_queries_executed"])
        self.assertTrue(ev["data_properties"])
        self.assertTrue(ev["relationship_triples"])
        self.assertNotEqual(data["cube_schema_validation_status"], "verified")

    def test_7_nonexistent_entity_rejected_cleanly(self) -> None:
        app = create_app()

        def script(question: str):
            ont = ontology_lookup("NonExistent_Turbocharger_XYZ", include_traceability=True)
            return [
                _make_fake_event(
                    "ontology_lookup",
                    {"business_term": "NonExistent_Turbocharger_XYZ", "include_traceability": True},
                    ont,
                ),
                _make_fake_event(text="No matching entity found in the active ontology."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Inspect NonExistent_Turbocharger_XYZ"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["ontology_context"]["found"])
        self.assertEqual(data["evidence"]["tool_execution_status"], "no_matches")
        self.assertEqual(data["evidence"]["retrieval_result_count"], 0)

    def test_8_insufficient_evidence_and_no_tool_greeting_truthful(self) -> None:
        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [_make_fake_event(text="Insufficient evidence without tool lookup.")]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Hello"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["data_sources"], [])
        self.assertEqual(data["cube_schema_validation_status"], "not_validated")
        self.assertIsNone(data["evidence"])

    def test_9_large_diagnostic_prompt_accepted_and_excessive_rejected_422(self) -> None:
        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [_make_fake_event(text="Large diagnostic prompt processed.")]
        )
        client = TestClient(app)

        # >4000 chars (previously 422) now succeeds cleanly
        long_prompt = "Analyze Braking_System_001. " + ("detail " * 700)
        self.assertGreater(len(long_prompt), 4000)
        self.assertLess(len(long_prompt), 16000)
        r_ok = client.post("/api/chat", json={"message": long_prompt})
        self.assertEqual(r_ok.status_code, 200)

        # >16000 chars returns clean 422
        too_long = "x" * 16500
        r_422 = client.post("/api/chat", json={"message": too_long})
        self.assertEqual(r_422.status_code, 422)
        self.assertIsInstance(r_422.json().get("detail"), list)

    def test_10_gemini_rate_limit_429_and_backend_timeout_504(self) -> None:
        import asyncio
        import os

        app = create_app()

        class _RateLimitedRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                raise RuntimeError("429 ResourceExhausted quota exceeded")
                yield  # pragma: no cover

        app.state.runner = _RateLimitedRunner()
        client = TestClient(app)
        r_429 = client.post("/api/chat", json={"message": "Diagnose Braking_System_001"})
        self.assertEqual(r_429.status_code, 429)
        self.assertIn("quota", r_429.json()["detail"].lower())

        class _SlowRunner:
            async def run_async(self, user_id: str, session_id: str, new_message):
                await asyncio.sleep(0.5)
                yield _make_fake_event(text="too late")

        app.state.runner = _SlowRunner()
        prev = os.environ.get("CHAT_EXECUTION_TIMEOUT_SECONDS")
        os.environ["CHAT_EXECUTION_TIMEOUT_SECONDS"] = "0.05"
        try:
            r_504 = client.post("/api/chat", json={"message": "Diagnose Braking_System_001"})
            self.assertEqual(r_504.status_code, 504)
            self.assertIn("timed out", r_504.json()["detail"].lower())
        finally:
            if prev is None:
                os.environ.pop("CHAT_EXECUTION_TIMEOUT_SECONDS", None)
            else:
                os.environ["CHAT_EXECUTION_TIMEOUT_SECONDS"] = prev


if __name__ == "__main__":
    unittest.main()
