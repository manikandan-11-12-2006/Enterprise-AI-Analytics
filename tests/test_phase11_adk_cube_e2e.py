"""Phase 11 tests: ADK tools + live Cube Core integration, ContextVar isolation, and formatting."""

from __future__ import annotations

import asyncio
import json
import unittest

import httpx

from backend.cube import CubeClient, CubeConfig, CubeSchemaValidator
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    get_backend_user_id,
    ontology_lookup,
    query_cube,
    reset_backend_user_id,
    result_formatter,
    set_backend_user_id,
    set_cube_client,
)

ALL_8_LIVE_META = {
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
                {"name": "Production.plantID", "type": "string"},
                {"name": "Production.plantName", "type": "string"},
                {"name": "Production.region", "type": "string"},
                {"name": "Production.productionDate", "type": "time"},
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
            ],
            "dimensions": [{"name": "Finance.currency", "type": "string"}],
            "segments": [],
        },
        {
            "name": "Sales",
            "measures": [
                {"name": "Sales.orderCount", "type": "count"},
                {"name": "Sales.totalOrderedUnits", "type": "sum"},
            ],
            "dimensions": [
                {"name": "Sales.customerName", "type": "string"},
                {"name": "Sales.region", "type": "string"},
            ],
            "segments": [],
        },
        {
            "name": "Supplier",
            "measures": [
                {"name": "Supplier.supplierCount", "type": "count"},
                {"name": "Supplier.avgSupplierRating", "type": "avg"},
            ],
            "dimensions": [
                {"name": "Supplier.supplierName", "type": "string"},
                {"name": "Supplier.supplierCountry", "type": "string"},
            ],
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


class TestPhase11AdkCubeIntegration(unittest.TestCase):
    def tearDown(self) -> None:
        set_cube_client(None)

    def test_contextvar_reset_on_exception_and_concurrent_isolation(self) -> None:
        self.assertEqual(get_backend_user_id(), "default_user")
        tok = set_backend_user_id("viewer_user")
        try:
            self.assertEqual(get_backend_user_id(), "viewer_user")
            try:
                raise RuntimeError("simulated request error")
            except RuntimeError:
                pass
        finally:
            reset_backend_user_id(tok)
        self.assertEqual(get_backend_user_id(), "default_user")

        async def worker(uid: str, delay: float) -> str:
            t = set_backend_user_id(uid)
            try:
                await asyncio.sleep(delay)
                return get_backend_user_id()
            finally:
                reset_backend_user_id(t)

        async def run_concurrent() -> tuple[str, str]:
            return await asyncio.gather(
                worker("viewer_user", 0.03),
                worker("default_user", 0.01),
            )

        res = asyncio.run(run_concurrent())
        self.assertEqual(res, ["viewer_user", "default_user"])
        self.assertEqual(get_backend_user_id(), "default_user")

    def test_result_formatter_numeric_strings_decimals_nulls_and_sorting(self) -> None:
        # Numeric sorting: 18500 > 9400 (lexicographically "9400" > "18500")
        live_rows = [
            {"Product.productName": "ACC System", "Warranty.totalWarrantyAmount": "9400"},
            {"Product.productName": "AEB System", "Warranty.totalWarrantyAmount": "18500"},
            {"Product.productName": "LKA System", "Warranty.totalWarrantyAmount": None},
            {"Product.productName": "Unknown", "Warranty.totalWarrantyAmount": "invalid"},
        ]
        fmt = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {
                    "measures": ["Warranty.totalWarrantyAmount"],
                    "dimensions": ["Product.productName"],
                },
                "rows": live_rows,
            }
        )
        self.assertEqual(fmt["data_source"], "live_cube_core")
        self.assertEqual(fmt["chart_type"], "bar")
        self.assertIn("AEB System (18,500)", fmt["summary"])
        self.assertEqual(fmt["chart_data"]["series"][0]["values"], [9400.0, 18500.0, None, None])

        # Decimal KPI formatting (must not round to whole integer)
        kpi_fmt = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {"measures": ["Quality.avgDefectRate"], "dimensions": []},
                "rows": [{"Quality.avgDefectRate": "2.4"}],
            }
        )
        self.assertEqual(kpi_fmt["chart_type"], "kpi")
        self.assertEqual(kpi_fmt["summary"], "Quality.avgDefectRate = 2.4")

        # Live time dimension triggers line chart
        time_fmt = result_formatter(
            {
                "status": "success",
                "data_source": "live_cube_core",
                "query": {
                    "measures": ["ADASValidation.testCount"],
                    "dimensions": [],
                    "time_dimension": "ADASValidation.testDate",
                    "granularity": "month",
                },
                "rows": [
                    {"ADASValidation.testDate.month": "2026-10-01", "ADASValidation.testCount": "2"},
                    {"ADASValidation.testDate.month": "2026-11-01", "ADASValidation.testCount": "3"},
                ],
            }
        )
        self.assertEqual(time_fmt["chart_type"], "line")
        self.assertEqual(time_fmt["chart_data"]["labels"], ["2026-10-01", "2026-11-01"])

    def test_schema_validator_segments_time_granularities_and_filters(self) -> None:
        ok = CubeSchemaValidator.validate_query_members(
            measures=["Quality.totalDefectQuantity"],
            dimensions=["Quality.batchNumber"],
            meta_payload=ALL_8_LIVE_META,
            segments=["Quality.criticalDefects"],
            time_dimension="Quality.inspectionDate",
            granularity="month",
            filters=[{"member": "Quality.defectType", "operator": "equals", "values": ["Optical Alignment"]}],
        )
        self.assertTrue(ok["approved"])

        bad_seg = CubeSchemaValidator.validate_query_members(
            measures=["Quality.totalDefectQuantity"],
            dimensions=[],
            meta_payload=ALL_8_LIVE_META,
            segments=["Quality.fakeSegment"],
        )
        self.assertFalse(bad_seg["approved"])

        bad_gran = CubeSchemaValidator.validate_query_members(
            measures=["Quality.totalDefectQuantity"],
            dimensions=[],
            meta_payload=ALL_8_LIVE_META,
            time_dimension="Quality.inspectionDate",
            granularity="decade",
        )
        self.assertFalse(bad_gran["approved"])

        raw_sql_flt = CubeSchemaValidator.validate_query_members(
            measures=["Quality.totalDefectQuantity"],
            dimensions=[],
            meta_payload=ALL_8_LIVE_META,
            filters=[{"sql": "1=1"}],
        )
        self.assertFalse(raw_sql_flt["approved"])

        bad_op = CubeSchemaValidator.validate_query_members(
            measures=["Quality.totalDefectQuantity"],
            dimensions=[],
            meta_payload=ALL_8_LIVE_META,
            filters=[{"member": "Quality.defectType", "operator": "DROP_TABLE", "values": ["x"]}],
        )
        self.assertFalse(bad_op["approved"])

    def test_all_eight_domains_and_failure_modes_through_adk_tools(self) -> None:
        captured_loads: list[tuple[str, dict]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=ALL_8_LIVE_META)
            if request.url.path == "/cubejs-api/v1/load":
                body = json.loads(request.content.decode("utf-8"))
                captured_loads.append((request.headers.get("Authorization", ""), body["query"]))
                q = body["query"]
                m0 = q["measures"][0]
                return httpx.Response(200, json={"data": [{m0: "42"}]})
            return httpx.Response(404)

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4000",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(config=cfg, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        )

        # Scenarios 1-8: all 8 Cube domains queryable via query_cube()
        domain_queries = [
            (["Production.totalProductionQuantity"], ["Production.plantName"], [], None, None),
            (["Product.productCount"], ["Product.productName"], [], None, None),
            (["Quality.totalDefectQuantity"], ["Quality.batchNumber"], ["Quality.criticalDefects"], None, None),
            (["Finance.totalProductionCost"], ["Finance.currency"], [], None, None),
            (["Sales.orderCount"], ["Sales.customerName"], [], None, None),
            (["Supplier.avgSupplierRating"], ["Supplier.supplierName"], [], None, None),
            (["ADASValidation.passedTestCount"], [], [], "ADASValidation.testDate", "month"),
            (["Warranty.totalWarrantyAmount"], ["Warranty.claimStatus"], [], None, None),
        ]
        for measures, dims, segs, tdim, gran in domain_queries:
            res = query_cube(
                measures=measures,
                dimensions=dims,
                segments=segs,
                time_dimension=tdim,
                granularity=gran,
            )
            self.assertEqual(res["status"], "success", f"Failed for {measures}")
            self.assertEqual(res["data_source"], "live_cube_core")

        # Scenario 9: Cross-domain ontology traceability
        trace = ontology_lookup("AEB", include_traceability=True)
        self.assertTrue(trace["found"])
        self.assertGreaterEqual(len(trace["cross_domain_trace"]["sparql_trace_rows"]), 2)

        # Scenario 10: Backend ContextVar identity propagated to JWT
        tok = set_backend_user_id("viewer_user")
        try:
            res_v = query_cube(measures=["Production.batchCount"], dimensions=["Production.plantID"])
            self.assertEqual(res_v["status"], "success")
        finally:
            reset_backend_user_id(tok)

        # Scenario 11: Unsupported concept rejected
        unsup = ontology_lookup("profit margin")
        self.assertFalse(unsup["found"])

        # Scenario 12: Cube Core unavailable -> fail closed, NO synthetic fallback
        def down_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "down"})

        set_cube_client(
            CubeClient(config=cfg, http_client=httpx.Client(transport=httpx.MockTransport(down_handler)))
        )
        down_res = query_cube(measures=["Orders.totalRevenue"])
        self.assertEqual(down_res["status"], "error")
        self.assertEqual(down_res["error_code"], "CUBE_CORE_UNAVAILABLE")
        self.assertEqual(down_res["data_source"], "live_cube_core_unavailable")
        self.assertEqual(down_res["rows"], [])


if __name__ == "__main__":
    unittest.main()
