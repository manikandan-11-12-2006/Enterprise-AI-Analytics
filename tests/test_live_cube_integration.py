"""Mocked Cube Core API tests for Phase 8 connector, JWT signing, and schema validation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import unittest

import httpx

from backend.cube import (
    CubeClient,
    CubeClientError,
    CubeConfig,
    CubeSchemaValidator,
    load_cube_config,
    mint_backend_cube_jwt,
)
from backend.ontology import CubeSemanticMapper, OntologyConnector
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    query_cube,
    set_cube_client,
)

MOCK_LIVE_META = {
    "cubes": [
        {
            "name": "Production",
            "title": "Production",
            "measures": [
                {
                    "name": "Production.totalProductionQuantity",
                    "type": "number",
                    "title": "Total Production Quantity",
                }
            ],
            "dimensions": [
                {
                    "name": "Production.plantName",
                    "type": "string",
                    "title": "Plant Name",
                }
            ],
            "segments": [],
        },
        {
            "name": "Finance",
            "title": "Finance",
            "measures": [
                {
                    "name": "Finance.totalRevenueAmount",
                    "type": "number",
                    "title": "Total Revenue Amount",
                }
            ],
            "dimensions": [],
            "segments": [],
        },
    ]
}


class TestLiveCubeIntegrationMocked(unittest.TestCase):
    def tearDown(self) -> None:
        set_cube_client(None)

    def test_default_mode_remains_synthetic_when_live_not_configured(self) -> None:
        cfg = load_cube_config()
        self.assertEqual(cfg.execution_mode, "synthetic")
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"])
        self.assertTrue(meta["valid"])
        self.assertEqual(meta["execution_backend"], "synthetic_cube_core")
        self.assertEqual(meta["cube_schema_validation_status"], "pending")

    def test_backend_jwt_minting_and_signature_verification(self) -> None:
        secret = "test-backend-only-secret"
        token = mint_backend_cube_jwt("default_user", secret=secret, ttl_seconds=120)
        parts = token.split(".")
        self.assertEqual(len(parts), 3)

        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
        self.assertEqual(parts[2], expected_b64)

        padded_payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded_payload))
        self.assertEqual(claims["sub"], "default_user")
        self.assertEqual(claims["role"], "analyst")
        self.assertEqual(
            claims["securityContext"]["plantIDs"],
            ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"],
        )

        with self.assertRaises(CubeClientError):
            mint_backend_cube_jwt("default_user", secret="")

    def test_live_mode_fails_closed_when_cube_unavailable(self) -> None:
        def failing_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "service unavailable"})

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4000",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        client = CubeClient(
            config=cfg,
            http_client=httpx.Client(transport=httpx.MockTransport(failing_handler)),
        )
        set_cube_client(client)

        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"])
        self.assertFalse(meta["valid"])
        self.assertEqual(meta["error_code"], "CUBE_CORE_UNAVAILABLE")
        self.assertEqual(meta["execution_backend"], "live_cube_core")

        # Must fail closed — NEVER fall back to synthetic Orders
        res = query_cube(measures=["Orders.totalRevenue"])
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["error_code"], "CUBE_CORE_UNAVAILABLE")
        self.assertEqual(res["data_source"], "live_cube_core_unavailable")
        self.assertEqual(res["rows"], [])

    def test_live_mode_reconciles_schema_and_executes_only_verified_members(self) -> None:
        captured_auth_headers: list[str] = []
        load_calls: list[dict] = []

        def mock_handler(request: httpx.Request) -> httpx.Response:
            captured_auth_headers.append(request.headers.get("Authorization", ""))
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=MOCK_LIVE_META)
            if request.url.path == "/cubejs-api/v1/load":
                body = json.loads(request.content.decode("utf-8"))
                load_calls.append(body)
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "Production.plantName": "Chennai Plant",
                                "Production.totalProductionQuantity": 500,
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4000",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        client = CubeClient(
            config=cfg,
            http_client=httpx.Client(transport=httpx.MockTransport(mock_handler)),
        )
        set_cube_client(client)

        # 1. Ontology reconciliation reports partial match without inventing missing Cubes
        conn = OntologyConnector()
        ont_cat = CubeSemanticMapper(conn.graph).build_catalog()
        reconciled = CubeSchemaValidator.reconcile_with_ontology(ont_cat, MOCK_LIVE_META)
        self.assertEqual(reconciled["cube_schema_validation_status"], "partial")
        self.assertEqual(reconciled["matched_cubes"], ["Finance", "Production"])
        self.assertIn("Quality", reconciled["missing_in_cube"])
        self.assertIn("Production.totalProductionQuantity", reconciled["verified_measures"])

        # 2. Verified members execute against mocked /cubejs-api/v1/load with backend JWT
        res = query_cube(
            measures=["Production.totalProductionQuantity"],
            dimensions=["Production.plantName"],
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["data_source"], "live_cube_core")
        self.assertEqual(res["row_count"], 1)
        self.assertEqual(len(load_calls), 1)
        self.assertTrue(all(h.startswith("Bearer ") for h in captured_auth_headers))

        # 3. Unverified ontology member is rejected before /load is called
        rejected = query_cube(measures=["Quality.totalDefectQuantity"])
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["error_code"], "UNSUPPORTED_MEMBERS")
        self.assertEqual(len(load_calls), 1)

    def test_product_and_quality_cube_reconciliation_and_execution(self) -> None:
        product_quality_meta = {
            "cubes": [
                {
                    "name": "Product",
                    "measures": [{"name": "Product.productCount", "type": "count"}],
                    "dimensions": [
                        {"name": "Product.productID", "type": "string"},
                        {"name": "Product.productName", "type": "string"},
                        {"name": "Product.productCategory", "type": "string"},
                        {"name": "Product.productVersion", "type": "string"},
                    ],
                    "segments": [],
                },
                {
                    "name": "Quality",
                    "measures": [
                        {"name": "Quality.totalDefectQuantity", "type": "sum"},
                        {"name": "Quality.avgDefectRate", "type": "avg"},
                        {"name": "Quality.inspectionCount", "type": "countDistinct"},
                    ],
                    "dimensions": [
                        {"name": "Quality.inspectionID", "type": "string"},
                        {"name": "Quality.batchNumber", "type": "string"},
                        {"name": "Quality.plantID", "type": "string"},
                        {"name": "Quality.defectType", "type": "string"},
                        {"name": "Quality.defectStatus", "type": "string"},
                        {"name": "Quality.severity", "type": "string"},
                        {"name": "Quality.inspectionDate", "type": "time"},
                    ],
                    "segments": [{"name": "Quality.criticalDefects"}],
                },
            ]
        }

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=product_quality_meta)
            if request.url.path == "/cubejs-api/v1/load":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "Quality.batchNumber": "BATCH-AEB-2026-01",
                                "Quality.totalDefectQuantity": "12",
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        cfg = CubeConfig(
            api_url="http://mock-cube.local:4000",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(
                config=cfg,
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
        )

        meta = cube_metadata_lookup(
            measures=["Quality.totalDefectQuantity", "Quality.avgDefectRate"],
            dimensions=["Quality.batchNumber", "Product.productName"],
        )
        self.assertTrue(meta["valid"])
        self.assertEqual(meta["execution_backend"], "live_cube_core")
        self.assertIn("Product", meta["schema_reconciliation"]["matched_cubes"])
        self.assertIn("Quality", meta["schema_reconciliation"]["matched_cubes"])

        res = query_cube(
            measures=["Quality.totalDefectQuantity"],
            dimensions=["Quality.batchNumber"],
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["data_source"], "live_cube_core")
        self.assertEqual(res["rows"][0]["Quality.batchNumber"], "BATCH-AEB-2026-01")

    def test_all_eight_cubes_reconcile_as_verified(self) -> None:
        all_eight_meta = {
            "cubes": [
                {
                    "name": "Product",
                    "measures": [{"name": "Product.productCount", "type": "count"}],
                    "dimensions": [
                        {"name": "Product.productName", "type": "string"},
                        {"name": "Product.productCategory", "type": "string"},
                    ],
                },
                {
                    "name": "Production",
                    "measures": [{"name": "Production.totalProductionQuantity", "type": "sum"}],
                    "dimensions": [
                        {"name": "Production.plantName", "type": "string"},
                        {"name": "Production.productionLineID", "type": "string"},
                        {"name": "Production.plantID", "type": "string"},
                        {"name": "Production.productionDate", "type": "time"},
                        {"name": "Production.productionStatus", "type": "string"},
                    ],
                },
                {
                    "name": "Quality",
                    "measures": [
                        {"name": "Quality.totalDefectQuantity", "type": "sum"},
                        {"name": "Quality.avgDefectRate", "type": "avg"},
                    ],
                    "dimensions": [
                        {"name": "Quality.defectType", "type": "string"},
                        {"name": "Quality.inspectionDate", "type": "time"},
                    ],
                },
                {
                    "name": "Finance",
                    "measures": [
                        {"name": "Finance.totalProductionCost", "type": "sum"},
                        {"name": "Finance.totalRevenueAmount", "type": "sum"},
                        {"name": "Finance.totalMaterialCost", "type": "sum"},
                    ],
                    "dimensions": [{"name": "Finance.currency", "type": "string"}],
                },
                {
                    "name": "Sales",
                    "measures": [{"name": "Sales.orderCount", "type": "count"}],
                    "dimensions": [{"name": "Sales.customerName", "type": "string"}],
                },
                {
                    "name": "Supplier",
                    "measures": [{"name": "Supplier.supplierCount", "type": "count"}],
                    "dimensions": [{"name": "Supplier.supplierName", "type": "string"}],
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
                },
            ]
        }

        conn = OntologyConnector()
        ont_cat = CubeSemanticMapper(conn.graph).build_catalog()
        rec = CubeSchemaValidator.reconcile_with_ontology(ont_cat, all_eight_meta)
        self.assertEqual(rec["cube_schema_validation_status"], "verified")
        self.assertEqual(len(rec["matched_cubes"]), 8)
        self.assertEqual(rec["missing_in_cube"], [])
        self.assertEqual(rec["unverified_ontology_measures"], [])
        self.assertEqual(rec["unverified_ontology_dimensions"], [])


if __name__ == "__main__":
    unittest.main()
