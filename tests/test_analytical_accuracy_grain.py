"""Regression tests for grain-aware Cube aggregation, safe totals, and defect-rate clarity."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.api import create_app
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import result_formatter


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


class TestAnalyticalAccuracyAndGrain(unittest.TestCase):
    def test_1_production_quantity_by_plant_safe_total_2400(self) -> None:
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "query": {
                "measures": ["Production.totalProductionQuantity"],
                "dimensions": ["Production.plantName"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"},
                {"Production.plantName": "Pune Plant", "Production.totalProductionQuantity": "740"},
                {"Production.plantName": "Stuttgart Plant", "Production.totalProductionQuantity": "260"},
            ],
            "row_count": 3,
        }
        fmt = result_formatter(qr)
        self.assertTrue(fmt["grand_total_safe"]["Production.totalProductionQuantity"])
        self.assertEqual(fmt["grand_totals"]["Production.totalProductionQuantity"], 2400)
        self.assertEqual(fmt["measure_grain"]["Production.totalProductionQuantity"], "production_batch")
        self.assertEqual(fmt["aggregation_warnings"], [])

    def test_2_production_by_plant_and_defect_type_blocks_1900_fanout_sum(self) -> None:
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "query": {
                "measures": ["Production.totalProductionQuantity", "Quality.totalDefectQuantity", "Quality.avgDefectRate"],
                "dimensions": ["Production.plantName", "Quality.defectType"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Quality.defectType": "Optical Alignment", "Production.totalProductionQuantity": "920", "Quality.totalDefectQuantity": "16", "Quality.avgDefectRate": "1.75"},
                {"Production.plantName": "Chennai Plant", "Quality.defectType": "Software Calibration", "Production.totalProductionQuantity": "500", "Quality.totalDefectQuantity": "5", "Quality.avgDefectRate": "2.4"},
                {"Production.plantName": "Chennai Plant", "Quality.defectType": "Power Integrity", "Production.totalProductionQuantity": "480", "Quality.totalDefectQuantity": "6", "Quality.avgDefectRate": "1.5"},
                {"Production.plantName": "Pune Plant", "Quality.defectType": "CAN Communication", "Production.totalProductionQuantity": "350", "Quality.totalDefectQuantity": "3", "Quality.avgDefectRate": "0.85"},
                {"Production.plantName": "Stuttgart Plant", "Quality.defectType": None, "Production.totalProductionQuantity": "260", "Quality.totalDefectQuantity": "0", "Quality.avgDefectRate": "0.6"},
            ],
            "row_count": 5,
        }
        fmt = result_formatter(qr)
        # Grouped rows are preserved, while non-additive Production total is blocked (not 1900!)
        self.assertEqual(len(fmt["rows"]), 5)
        self.assertFalse(fmt["grand_total_safe"]["Production.totalProductionQuantity"])
        self.assertIsNone(fmt["grand_totals"]["Production.totalProductionQuantity"])
        self.assertTrue(fmt["grand_total_safe"]["Quality.totalDefectQuantity"])
        self.assertEqual(fmt["grand_totals"]["Quality.totalDefectQuantity"], 30)
        self.assertTrue(any("one-to-many join" in w for w in fmt["aggregation_warnings"]))

    def test_3_defect_quantity_by_plant_safe_total_30(self) -> None:
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "query": {
                "measures": ["Quality.totalDefectQuantity"],
                "dimensions": ["Production.plantName"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Quality.totalDefectQuantity": "27"},
                {"Production.plantName": "Pune Plant", "Quality.totalDefectQuantity": "3"},
                {"Production.plantName": "Stuttgart Plant", "Quality.totalDefectQuantity": "0"},
            ],
            "row_count": 3,
        }
        fmt = result_formatter(qr)
        self.assertTrue(fmt["grand_total_safe"]["Quality.totalDefectQuantity"])
        self.assertEqual(fmt["grand_totals"]["Quality.totalDefectQuantity"], 30)

    def test_4_avg_defect_rate_and_stuttgart_zero_defect_clarity(self) -> None:
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "query": {
                "measures": ["Quality.avgDefectRate", "Quality.totalDefectQuantity"],
                "dimensions": ["Production.plantName"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Quality.avgDefectRate": "1.85", "Quality.totalDefectQuantity": "27"},
                {"Production.plantName": "Pune Plant", "Quality.avgDefectRate": "0.85", "Quality.totalDefectQuantity": "3"},
                {"Production.plantName": "Stuttgart Plant", "Quality.avgDefectRate": "0.6", "Quality.totalDefectQuantity": "0"},
            ],
            "row_count": 3,
        }
        fmt = result_formatter(qr)
        self.assertFalse(fmt["grand_total_safe"]["Quality.avgDefectRate"])
        self.assertIsNone(fmt["grand_totals"]["Quality.avgDefectRate"])
        defn = fmt["metric_definitions"]["Quality.avgDefectRate"]
        self.assertIn("stored inspection-level defectRate", defn)
        self.assertIn("NOT calculated", defn)

    def test_5_calculated_defect_ratio_at_compatible_plant_grain(self) -> None:
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "query": {
                "measures": ["Quality.totalDefectQuantity", "Production.totalProductionQuantity"],
                "dimensions": ["Production.plantName"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Quality.totalDefectQuantity": "27", "Production.totalProductionQuantity": "1400"},
                {"Production.plantName": "Pune Plant", "Quality.totalDefectQuantity": "3", "Production.totalProductionQuantity": "350"},
                {"Production.plantName": "Stuttgart Plant", "Quality.totalDefectQuantity": "0", "Production.totalProductionQuantity": "260"},
            ],
            "row_count": 3,
        }
        fmt = result_formatter(qr)
        ratios = {r["label"]: r["calculated_defect_ratio_pct"] for r in fmt["calculated_defect_ratios"]}
        self.assertEqual(ratios["Chennai Plant"], 1.93)
        self.assertEqual(ratios["Pune Plant"], 0.86)
        self.assertEqual(ratios["Stuttgart Plant"], 0.0)
        self.assertEqual(ratios["Overall (Calculated)"], 1.49)

    def test_6_fastapi_evidence_exposes_grain_safe_totals_and_warnings(self) -> None:
        app = create_app()
        qr = {
            "status": "success",
            "data_source": "live_cube_core",
            "cube_schema_validation_status": "verified",
            "query": {
                "measures": ["Production.totalProductionQuantity", "Quality.totalDefectQuantity"],
                "dimensions": ["Production.plantName", "Quality.defectType"],
            },
            "rows": [
                {"Production.plantName": "Chennai Plant", "Quality.defectType": "Optical Alignment", "Production.totalProductionQuantity": "920", "Quality.totalDefectQuantity": "16"},
            ],
            "row_count": 1,
        }
        fmt = result_formatter(qr)
        app.state.runner = _ScriptedRunner(
            lambda q: [
                _make_fake_event("query_cube", {}, qr),
                _make_fake_event("result_formatter", {}, fmt),
                _make_fake_event(text="Grouped rows returned without summing overlapping batches."),
            ]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Show production quantity by plant and defect type."})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["measure_grain"]["Production.totalProductionQuantity"], "production_batch")
        self.assertFalse(ev["grand_total_safe"]["Production.totalProductionQuantity"])
        self.assertTrue(ev["aggregation_warnings"])
        self.assertTrue(ev["raw_rows"])


if __name__ == "__main__":
    unittest.main()
