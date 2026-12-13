"""Stage 8.3 regression tests for semantic retrieval precision and scenario evidence validation."""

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


@unittest.skipUnless(_BRAKING_TTL.exists(), "Braking_System_001 normalized.ttl not present")
class TestStage83SemanticPrecision(unittest.TestCase):
    def setUp(self) -> None:
        set_shared_ontology_source(_BRAKING_TTL, "turtle")

    def tearDown(self) -> None:
        set_shared_ontology_source(None, "turtle")

    def test_1_exact_iri_and_local_name_matching(self) -> None:
        iri = "https://valeo-ontology.netlify.app/ontology/braking-system#Hypothesis_Hydraulic_Pressure_Loss"
        res_iri = ontology_lookup(iri)
        self.assertTrue(res_iri["found"])
        self.assertEqual(res_iri["matches"][0]["name"], "Hypothesis_Hydraulic_Pressure_Loss")
        self.assertEqual(res_iri["matches"][0]["match_type"], "exact_match")
        self.assertEqual(res_iri["matches"][0]["matched_field"], "iri")
        self.assertEqual(res_iri["matches"][0]["relevance_category"], "exact")

        res_local = ontology_lookup("Hypothesis_Hydraulic_Pressure_Loss")
        self.assertTrue(res_local["found"])
        self.assertEqual(res_local["matches"][0]["match_type"], "exact_match")
        self.assertEqual(res_local["matches"][0]["matched_field"], "local_name")
        self.assertIn("Exact local_name match", res_local["matches"][0]["match_explanation"])

    def test_2_normalized_phrase_and_label_matching(self) -> None:
        res_phrase = ontology_lookup("hydraulic pressure loss")
        self.assertTrue(res_phrase["found"])
        top = res_phrase["matches"][0]
        self.assertEqual(top["name"], "Hypothesis_Hydraulic_Pressure_Loss")
        self.assertIn(top["match_type"], {"normalized_name_match", "label_match"})
        self.assertIn(top["relevance_category"], {"high", "medium"})

        res_label = ontology_lookup("Scenario: Brake Response Failure 001")
        self.assertTrue(res_label["found"])
        self.assertEqual(res_label["matches"][0]["name"], "Scenario_Brake_Response_Failure_001")

    def test_3_partial_and_comment_only_matching_classified_low(self) -> None:
        res_valve = ontology_lookup("valve")
        self.assertTrue(res_valve["found"])
        for m in res_valve["matches"]:
            self.assertEqual(m["match_type"], "description_match")
            self.assertEqual(m["relevance_category"], "low")
            self.assertIn("comment/description", m["match_explanation"])

        # Ambiguous word found only in ontology comment
        res_bench = ontology_lookup("bench")
        self.assertTrue(res_bench["found"])
        self.assertTrue(all(m["match_type"] == "description_match" for m in res_bench["matches"]))

    def test_4_ranking_order_and_duplicate_prevention(self) -> None:
        # "Brake" matches many entities across local_name, label, and description
        res = ontology_lookup("Brake")
        self.assertTrue(res["found"])
        uris = [m["uri"] for m in res["matches"]]
        self.assertEqual(len(uris), len(set(uris)), "Duplicate URIs returned")
        tiers = [m["rank_tier"] for m in res["matches"]]
        self.assertEqual(tiers, sorted(tiers), "Matches not sorted deterministically by rank tier")

    def test_5_truncation_reporting_and_no_match(self) -> None:
        res_broad = ontology_lookup("Brake")
        self.assertGreaterEqual(res_broad["total_matches_available"], len(res_broad["matches"]))
        if res_broad["total_matches_available"] > 25:
            self.assertTrue(res_broad["results_truncated"])

        res_none = ontology_lookup("NonExistent_Turbocharger_XYZ_999")
        self.assertFalse(res_none["found"])
        self.assertEqual(res_none["match_type"], "no_match")
        self.assertEqual(res_none["matches"], [])

    def test_6_component_and_diagnostic_code_queries(self) -> None:
        res_comp = ontology_lookup("Brake_Pressure_Sensor", include_traceability=True)
        self.assertTrue(res_comp["found"])
        self.assertEqual(res_comp["matches"][0]["name"], "Brake_Pressure_Sensor")
        self.assertEqual(res_comp["matches"][0]["match_type"], "exact_match")

        res_code = ontology_lookup("SIM_LOW_BRAKE_PRESSURE", include_traceability=True)
        self.assertTrue(res_code["found"])
        self.assertEqual(res_code["matches"][0]["name"], "SIM_LOW_BRAKE_PRESSURE")
        self.assertEqual(res_code["matches"][0]["match_type"], "exact_match")

    def test_7_scenario_evidence_limitations_and_derived_observation(self) -> None:
        res = ontology_lookup("Scenario_Brake_Response_Failure_001", include_traceability=True)
        self.assertTrue(res["found"])
        scenarios = res["scenario_evidence"]
        self.assertTrue(scenarios)
        sc = next(s for s in scenarios if s["scenario_id"] == "Scenario_Brake_Response_Failure_001")
        self.assertEqual(sc["literal_evidence_type"], "literal_ontology_evidence")
        self.assertEqual(sc["literal_properties"].get("actualBrakePressure"), "5")
        self.assertEqual(sc["literal_properties"].get("expectedBrakePressure"), "45")
        self.assertEqual(sc["explicit_relationship_count"], 0)
        self.assertEqual(sc["derived_observation_type"], "derived_observation")
        self.assertTrue(sc["missing_relationships"])

    def test_8_fastapi_inspector_evidence_classifications_and_regression(self) -> None:
        app = create_app()

        def script(question: str):
            ont = ontology_lookup("Braking_System_001", include_traceability=True)
            return [
                _make_fake_event("ontology_lookup", {"business_term": "Braking_System_001", "include_traceability": True}, ont),
                _make_fake_event(text="Grounded braking analysis."),
            ]

        app.state.runner = _ScriptedRunner(script)
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Analyze Braking_System_001"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["matching_method"], "tiered_sparql_resolution")
        self.assertEqual(ev["top_match_type"], "exact_match")
        self.assertTrue(ev["scenario_evidence"])
        hyps = ev["hypothesis_evidence"]
        self.assertEqual(len(hyps), 8)
        self.assertTrue(all(not h["root_cause_confirmed"] for h in hyps))
        caliper = next(h for h in hyps if h["hypothesis_id"] == "Hypothesis_Brake_Caliper_Failure")
        self.assertEqual(caliper["diagnostic_code_association_type"], "unavailable")

        # Default automotive ontology regression
        set_shared_ontology_source(None, "turtle")
        res_def = ontology_lookup("total revenue")
        self.assertTrue(res_def["found"])
        self.assertIn("Finance", res_def["available_cubes"])


if __name__ == "__main__":
    unittest.main()
