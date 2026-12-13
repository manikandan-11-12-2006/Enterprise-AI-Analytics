"""Stage 8.2 regression tests for diagnostic reasoning accuracy & evidence validation."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from rdflib import Graph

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


@unittest.skipUnless(_BRAKING_TTL.exists(), "Braking_System_001 normalized.ttl not present")
class TestStage82DiagnosticAccuracy(unittest.TestCase):
    def setUp(self) -> None:
        set_shared_ontology_source(_BRAKING_TTL, "turtle")
        self.connector = get_shared_ontology_connector()

    def tearDown(self) -> None:
        set_shared_ontology_source(None, "turtle")

    def test_1_all_eight_hypotheses_and_genuine_rdf_triples(self) -> None:
        res = ontology_lookup("Braking_System_001", include_traceability=True)
        hyps = res["hypothesis_evidence"]
        self.assertEqual(len(hyps), 8)

        g = Graph()
        g.parse(str(_BRAKING_TTL), format="turtle")
        local_triples = {
            (
                str(s).rsplit("#", 1)[-1].rsplit("/", 1)[-1],
                str(p).rsplit("#", 1)[-1].rsplit("/", 1)[-1],
                str(o).rsplit("#", 1)[-1].rsplit("/", 1)[-1],
            )
            for s, p, o in g
        }

        for h in hyps:
            self.assertNotEqual(h["confidence"], "unavailable")
            self.assertFalse(h["root_cause_confirmed"])
            self.assertEqual(h["inspection_status"], "Inspection_Required_Not_Confirmed")
            self.assertTrue(h["rdf_triples"])
            for t in h["rdf_triples"]:
                self.assertIn((t["subject"], t["predicate"], t["object"]), local_triples)

    def test_2_missing_diagnostic_code_link_reported_as_unavailable(self) -> None:
        res = ontology_lookup("Hypothesis_Brake_Caliper_Failure", include_traceability=True)
        caliper = next(
            h for h in res["hypothesis_evidence"] if h["hypothesis_id"] == "Hypothesis_Brake_Caliper_Failure"
        )
        self.assertEqual(caliper["diagnostic_code_association_type"], "unavailable")
        self.assertEqual(caliper["diagnostic_codes"], ["unavailable"])
        self.assertTrue(any("indicatesFault" in m for m in caliper["missing_evidence"]))

    def test_3_no_false_heuristic_diagnostic_code_matches(self) -> None:
        res = ontology_lookup("Braking_System_001", include_traceability=True)
        by_id = {h["hypothesis_id"]: h for h in res["hypothesis_evidence"]}

        # Explicit indicatesFault links only
        self.assertEqual(by_id["Hypothesis_ECU_Communication_Failure"]["diagnostic_codes"], ["SIM_ECU_COMMUNICATION"])
        self.assertEqual(by_id["Hypothesis_Hydraulic_Pressure_Loss"]["diagnostic_codes"], ["SIM_LOW_BRAKE_PRESSURE"])
        self.assertEqual(by_id["Hypothesis_Master_Cylinder_Failure"]["diagnostic_codes"], ["SIM_LOW_BRAKE_PRESSURE"])
        self.assertEqual(by_id["Hypothesis_Pedal_Sensor_Failure"]["diagnostic_codes"], ["SIM_BRAKE_PEDAL_SENSOR"])
        self.assertEqual(by_id["Hypothesis_Wheel_Speed_Sensor_Failure"]["diagnostic_codes"], ["SIM_WHEEL_SPEED_SENSOR"])
        self.assertEqual(
            set(by_id["Hypothesis_ABS_Modulator_Failure"]["diagnostic_codes"]),
            {"SIM_ABS_MODULATOR", "SIM_LOW_BRAKE_PRESSURE"},
        )
        self.assertEqual(
            set(by_id["Hypothesis_Brake_Line_Leakage"]["diagnostic_codes"]),
            {"SIM_BRAKE_FLUID_LOW", "SIM_LOW_BRAKE_PRESSURE"},
        )

    def test_4_confidence_interpretation_not_statistical_probability(self) -> None:
        res = ontology_lookup("Braking_System_001", include_traceability=True)
        h0 = res["hypothesis_evidence"][0]
        interp = h0["confidence_interpretation"].lower()
        self.assertIn("illustrative", interp)
        self.assertIn("0.0", interp)
        self.assertIn("1.0", interp)

    def test_5_conflicting_and_multiple_hypotheses_never_confirm_root_cause(self) -> None:
        app = create_app()

        def script(question: str):
            ont = ontology_lookup("Braking_System_001", include_traceability=True)
            return [
                _make_fake_event("ontology_lookup", {"business_term": "Braking_System_001", "include_traceability": True}, ont),
                _make_fake_event(text="Multiple competing hypotheses exist; none are confirmed without inspection."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Compare low brake pressure vs wheel speed readings"})
        self.assertEqual(resp.status_code, 200)
        hyps = resp.json()["evidence"]["hypothesis_evidence"]
        self.assertEqual(len(hyps), 8)
        self.assertTrue(all(not h["root_cause_confirmed"] for h in hyps))

    def test_6_invalid_entity_does_not_fabricate_evidence(self) -> None:
        res = ontology_lookup("NonExistent_Turbocharger_XYZ_999", include_traceability=True)
        self.assertFalse(res["found"])
        self.assertEqual(res["matches"], [])


if __name__ == "__main__":
    unittest.main()
