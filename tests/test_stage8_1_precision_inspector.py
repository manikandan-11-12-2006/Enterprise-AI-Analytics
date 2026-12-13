"""Stage 8.1 regression tests for ontology retrieval precision and inspector accuracy."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.ontology import set_shared_ontology_source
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
    def __init__(self, script_fn) -> None:
        self._script_fn = script_fn

    async def run_async(self, user_id: str, session_id: str, new_message):
        question = new_message.parts[0].text
        for ev in self._script_fn(question):
            yield ev


class TestStage81PrecisionAndInspector(unittest.TestCase):
    def tearDown(self) -> None:
        set_shared_ontology_source(None, "turtle")

    @unittest.skipUnless(_BRAKING_TTL.exists(), "Braking_System_001 normalized.ttl not present")
    def test_1_braking_only_skips_manufacturing_query_and_classifies_entities(self) -> None:
        set_shared_ontology_source(_BRAKING_TTL, "turtle")
        res = ontology_lookup("Braking_System_001", include_traceability=True)
        self.assertTrue(res["found"])
        self.assertNotIn("query_manufacturing_to_warranty_trace", res["sparql_queries_executed"])
        self.assertIn("query_braking_diagnostic_evidence", res["sparql_queries_executed"])
        self.assertIn("trace_cross_domain_chain", res["sparql_queries_executed"])

        ext = res["extracted_entities"]
        self.assertGreater(ext["unique_entity_count"], 10)
        self.assertIn("Brake_Sensor", ext["ontology_classes"])
        self.assertIn("Brake_Pressure_Sensor", ext["sensors"])
        self.assertIn("Reading_Brake_Pressure", ext["readings"])
        self.assertIn("SIM_LOW_BRAKE_PRESSURE", ext["diagnostic_codes"])
        self.assertIn("Hypothesis_Hydraulic_Pressure_Loss", ext["fault_hypotheses"])

        # Controlled trace bounds
        gt = res["cross_domain_trace"]["graph_trace"]
        self.assertLessEqual(gt["max_depth"], 3)
        self.assertLessEqual(gt["edge_count"], 60)

    def test_2_manufacturing_only_question_executes_enterprise_trace(self) -> None:
        set_shared_ontology_source(None, "turtle")
        res = ontology_lookup("production batch plant", include_traceability=False)
        self.assertTrue(res["found"])
        self.assertIn("query_manufacturing_to_warranty_trace", res["sparql_queries_executed"])
        self.assertNotIn("query_braking_diagnostic_evidence", res["sparql_queries_executed"])

    def test_3_warranty_only_question_executes_enterprise_trace(self) -> None:
        set_shared_ontology_source(None, "turtle")
        res = ontology_lookup("warranty claim", include_traceability=False)
        self.assertTrue(res["found"])
        self.assertIn("query_manufacturing_to_warranty_trace", res["sparql_queries_executed"])
        self.assertNotIn("query_braking_diagnostic_evidence", res["sparql_queries_executed"])

    def test_4_adas_only_question_executes_enterprise_trace(self) -> None:
        set_shared_ontology_source(None, "turtle")
        res = ontology_lookup("AEB", include_traceability=False)
        self.assertTrue(res["found"])
        self.assertIn("query_manufacturing_to_warranty_trace", res["sparql_queries_executed"])
        self.assertNotIn("query_braking_diagnostic_evidence", res["sparql_queries_executed"])
        self.assertGreater(res["cross_domain_trace"]["sparql_trace_count"], 0)

    def test_5_cross_domain_question_returns_trace_chain(self) -> None:
        set_shared_ontology_source(None, "turtle")
        res = ontology_lookup("Trace AEB batch to warranty claim", include_traceability=True)
        self.assertTrue(res["found"])
        self.assertIn("query_manufacturing_to_warranty_trace", res["sparql_queries_executed"])
        self.assertIn("trace_cross_domain_chain", res["sparql_queries_executed"])
        self.assertGreater(res["cross_domain_trace"]["sparql_trace_count"], 0)

    @unittest.skipUnless(_BRAKING_TTL.exists(), "Braking_System_001 normalized.ttl not present")
    def test_6_multihop_braking_diagnosis_inspector_metrics_and_hypotheses(self) -> None:
        set_shared_ontology_source(_BRAKING_TTL, "turtle")
        app = create_app()

        def script(question: str):
            ont = ontology_lookup("Braking_System_001", include_traceability=True)
            return [
                _make_fake_event("ontology_lookup", {"business_term": "Braking_System_001", "include_traceability": True}, ont),
                _make_fake_event(text="Braking fault diagnosis grounded in ontology."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Diagnose Braking_System_001 fault hypotheses"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertNotIn("query_manufacturing_to_warranty_trace", ev["sparql_queries_executed"])
        self.assertIn("query_braking_diagnostic_evidence", ev["sparql_queries_executed"])
        self.assertGreater(ev["extracted_entities"]["unique_entity_count"], 10)
        self.assertGreater(ev["object_property_triples_count"], 0)
        self.assertGreater(ev["data_property_assertions_count"], 0)
        self.assertGreater(ev["total_retrieved_triples"], ev["displayed_triples_count"])
        self.assertTrue(ev["hypothesis_evidence"])
        h0 = next(h for h in ev["hypothesis_evidence"] if h["hypothesis_id"] == "Hypothesis_Hydraulic_Pressure_Loss")
        self.assertTrue(h0["supporting_sensor_readings"])
        self.assertIn("Master_Cylinder", h0["requires_inspection_components"])
        self.assertIn("SIM_LOW_BRAKE_PRESSURE", h0["diagnostic_codes"])


if __name__ == "__main__":
    unittest.main()
