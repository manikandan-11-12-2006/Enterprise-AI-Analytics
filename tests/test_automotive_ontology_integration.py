"""Integration tests against the exported Automotive Enterprise Intelligence Turtle ontology."""

from __future__ import annotations

import unittest

from backend.ontology import (
    AUTOMOTIVE_ONTOLOGY_NS,
    DEFAULT_ONTOLOGY_PATH,
    CubeSemanticMapper,
    OntologyConnector,
    OntologyService,
)


class TestAutomotiveOntologyIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.connector = OntologyConnector()
        cls.connector.connect()
        cls.service = OntologyService.from_default_export()
        cls.mapper = CubeSemanticMapper(cls.connector.graph)

    def test_connector_loads_exported_turtle_and_metadata(self) -> None:
        self.assertTrue(DEFAULT_ONTOLOGY_PATH.exists())
        health = self.connector.health_check()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["detected_format"], "turtle")
        self.assertEqual(health["triple_count"], 1071)
        self.assertEqual(health["class_count"], 39)
        self.assertEqual(health["individual_count"], 56)
        self.assertEqual(health["object_property_count"], 35)
        self.assertEqual(health["data_property_count"], 40)

        meta = self.connector.get_ontology_metadata()
        self.assertEqual(
            meta["ontology_iri"],
            "https://example.org/ontology/automotive-enterprise-intelligence",
        )
        self.assertEqual(meta["base_namespace"], AUTOMOTIVE_ONTOLOGY_NS)
        self.assertEqual(meta["label"], "Automotive Enterprise Intelligence Ontology")

    def test_sparql_hierarchy_and_individual_queries(self) -> None:
        qs = self.connector.query_service

        finance_subclasses = qs.get_subclasses("Finance")
        subclass_names = {row["class"].split("#")[-1] for row in finance_subclasses}
        self.assertEqual(subclass_names, {"ProductionCost", "Revenue", "WarrantyClaim"})

        plants = qs.get_individuals_by_class("ManufacturingPlant")
        plant_names = {row["individual"].split("#")[-1] for row in plants}
        self.assertEqual(plant_names, {"Chennai_Plant", "Pune_Plant", "Stuttgart_Plant"})

        details = qs.get_individual_details("Sensor_Misalignment")
        self.assertEqual(details["name"], "Sensor_Misalignment")
        self.assertEqual(details["data_properties"]["severity"], "Critical")
        self.assertEqual(details["data_properties"]["defectType"], "Optical Alignment")
        out_targets = {link["target_name"] for link in details["outgoing_links"]}
        self.assertTrue(
            {"Batch_AEB_2026_01", "Front_Camera", "False_Braking", "CA_Calibrate_Fixture"}.issubset(
                out_targets
            )
        )

    def test_cube_semantic_mapper_catalog_and_pending_validation(self) -> None:
        catalog = self.mapper.build_catalog()
        self.assertEqual(catalog["cube_schema_validation_status"], "pending")
        self.assertEqual(
            set(catalog["cubes"].keys()),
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

        production = self.mapper.get_cube("Production")
        self.assertIsNotNone(production)
        assert production is not None
        self.assertTrue(production["is_queryable"])
        self.assertIn("Production.totalProductionQuantity", production["measures"])
        self.assertIn("Production.plantName", production["dimensions"])
        self.assertIn("Production.productionDate", production["dimensions"])
        self.assertEqual(production["security_context_keys"], ["plantID"])

        quality = self.mapper.get_cube("Quality")
        self.assertIsNotNone(quality)
        assert quality is not None
        self.assertIn("Quality.totalDefectQuantity", quality["measures"])
        self.assertIn("Quality.avgDefectRate", quality["measures"])
        self.assertIn("Quality.defectType", quality["dimensions"])
        self.assertIn("Quality.criticalDefects", quality["segments"])

        joins = self.mapper.get_join_graph()
        join_pairs = {(j["source_cube"], j["target_cube"]) for j in joins}
        self.assertEqual(join_pairs, {("Production", "Quality"), ("Warranty", "Product")})

        resolved = self.mapper.resolve_to_cube_members("Warranty Claim")
        self.assertTrue(resolved["found"])
        self.assertEqual(resolved["cube_schema_validation_status"], "pending")
        self.assertEqual(resolved["matches"][0]["cube_name"], "Warranty")

    def test_fail_closed_validation_on_real_ontology(self) -> None:
        strict = self.service.validate(require_security_context=True)
        self.assertEqual(strict["cube_annotated_concepts"], 30)
        # Fail-closed: ProductionBatch has securityContextKey="plantID" but defines
        # its measures/dimensions on DatatypeProperties rather than on the class itself.
        self.assertEqual(strict["valid_cube_mappings"], 0)
        batch_map = next(
            m for m in strict["mappings"] if m.subject_name == "ProductionBatch"
        )
        self.assertTrue(batch_map.has_security_context)
        self.assertEqual(batch_map.missing_fields, ["measure|dimension|segment"])

        relaxed = self.service.validate(require_security_context=False)
        self.assertEqual(relaxed["valid_cube_mappings"], 10)

    def test_cross_domain_traceability_aeb_and_acc(self) -> None:
        qs = self.connector.query_service

        aeb_rows = qs.query_manufacturing_to_warranty_trace("AEB")
        self.assertEqual(len(aeb_rows), 2)
        defects = {row["defect"].split("#")[-1] for row in aeb_rows}
        self.assertEqual(defects, {"Sensor_Misalignment", "Software_Configuration_Error"})

        # Verify full chain fields on the Sensor_Misalignment row
        sensor_row = next(
            r for r in aeb_rows if r["defect"].endswith("#Sensor_Misalignment")
        )
        self.assertEqual(sensor_row["plantName"], "Chennai Plant")
        self.assertTrue(sensor_row["region"].endswith("#APAC"))
        self.assertEqual(sensor_row["productionCostAmount"], "125000.00")
        self.assertEqual(sensor_row["inspectionID"], "QI-2026-001")
        self.assertTrue(sensor_row["component"].endswith("#Front_Camera"))
        self.assertTrue(sensor_row["supplier"].endswith("#Supplier_A"))
        self.assertTrue(sensor_row["failureMode"].endswith("#False_Braking"))
        self.assertTrue(sensor_row["feature"].endswith("#AEB_Feature"))
        self.assertTrue(sensor_row["validationTest"].endswith("#TC_AEB_001"))
        self.assertEqual(sensor_row["testStatus"], "Failed")
        self.assertTrue(sensor_row["correctiveAction"].endswith("#CA_Calibrate_Fixture"))
        self.assertEqual(sensor_row["purchaseOrderID"], "PO-2026-9001")
        self.assertEqual(sensor_row["revenueAmount"], "240000.00")
        self.assertEqual(sensor_row["warrantyAmount"], "18500.00")

        acc_rows = qs.query_manufacturing_to_warranty_trace("ACC")
        self.assertEqual(len(acc_rows), 1)
        self.assertTrue(acc_rows[0]["defect"].endswith("#ECU_Communication_Failure"))
        self.assertTrue(acc_rows[0]["supplier"].endswith("#Supplier_C"))
        self.assertEqual(acc_rows[0]["testStatus"], "Passed")
        self.assertEqual(acc_rows[0]["revenueAmount"], "185000.00")

        graph_trace = qs.trace_cross_domain_chain("Batch_AEB_2026_01", max_depth=6)
        self.assertEqual(graph_trace["node_count"], 56)
        self.assertEqual(graph_trace["edge_count"], 88)
        self.assertTrue(
            {
                "ProductionBatch",
                "ManufacturingPlant",
                "QualityInspection",
                "Defect",
                "FailureMode",
                "ADASFeature",
                "ValidationTest",
                "Supplier",
                "PurchaseOrder",
                "Revenue",
                "WarrantyClaim",
            }.issubset(set(graph_trace["types_reached"]))
        )


if __name__ == "__main__":
    unittest.main()
