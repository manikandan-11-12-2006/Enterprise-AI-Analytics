"""Unit tests for backend.ontology using temporary synthetic RDF test fixtures."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.ontology import (
    OntologyLoadError,
    OntologyService,
    detect_ontology_format,
    load_ontology,
    parse_ontology,
    validate_cube_mapping,
)

SAMPLE_TTL = """
@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix ex:   <http://example.org/test-ontology#> .
@prefix cube: <http://example.org/cube-ann#> .

ex:Metric a owl:Class ;
    rdfs:label "Metric" .

ex:Revenue a owl:Class ;
    rdfs:subClassOf ex:Metric ;
    rdfs:label "Revenue" ;
    skos:altLabel "Total Sales" ;
    rdfs:comment "Recognized order revenue." ;
    cube:cubeName "Orders" ;
    cube:viewName "OrdersOverview" ;
    cube:primaryKey "order_id" ;
    cube:measure "totalRevenue" ;
    cube:aggregationType "sum" ;
    cube:unitFormat "currency" ;
    cube:defaultTimeDimension "orderMonth" ;
    cube:supportedGranularities "day,month,quarter" ;
    cube:joinTargetCube "Customers" ;
    cube:joinRelationship "many_to_one" ;
    cube:joinKey "tenant_id", "customer_id" ;
    cube:securityContextKey "tenant_id" ;
    cube:isQueryable "true" .

ex:IncompleteMetric a owl:Class ;
    rdfs:label "Incomplete Metric" ;
    cube:cubeName "Orders" ;
    cube:measure "draftMeasure" .

ex:Region a owl:Class ;
    rdfs:label "Region" .

ex:NorthAmerica a owl:NamedIndividual, ex:Region ;
    rdfs:label "North America" .

ex:slicedBy a owl:ObjectProperty ;
    rdfs:label "sliced by" ;
    rdfs:domain ex:Revenue ;
    rdfs:range ex:Region .

ex:currencyCode a owl:DatatypeProperty ;
    rdfs:label "currency code" ;
    rdfs:domain ex:Revenue ;
    rdfs:range <http://www.w3.org/2001/XMLSchema#string> .

cube:cubeName a owl:AnnotationProperty ;
    rdfs:label "cubeName" .
"""

SAMPLE_OWL_XML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:ex="http://example.org/test-owl#">
  <owl:Ontology rdf:about="http://example.org/test-owl"/>
  <owl:Class rdf:about="http://example.org/test-owl#Order">
    <rdfs:label>Order</rdfs:label>
  </owl:Class>
  <owl:DatatypeProperty rdf:about="http://example.org/test-owl#orderAmount">
    <rdfs:label>Order Amount</rdfs:label>
    <rdfs:domain rdf:resource="http://example.org/test-owl#Order"/>
  </owl:DatatypeProperty>
</rdf:RDF>
"""

SAMPLE_JSON_LD = {
    "@context": {
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "owl": "http://www.w3.org/2002/07/owl#",
        "ex": "http://example.org/test-jsonld#",
    },
    "@graph": [
        {
            "@id": "ex:Product",
            "@type": "owl:Class",
            "rdfs:label": "Product",
        }
    ],
}


class TestOntologyModule(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

        self.ttl_path = self.tmp_dir / "sample.ttl"
        self.ttl_path.write_text(SAMPLE_TTL, encoding="utf-8")

        self.owl_path = self.tmp_dir / "sample.owl"
        self.owl_path.write_text(SAMPLE_OWL_XML, encoding="utf-8")

        self.jsonld_path = self.tmp_dir / "sample.json"
        self.jsonld_path.write_text(json.dumps(SAMPLE_JSON_LD), encoding="utf-8")

        self.plain_json_path = self.tmp_dir / "plain.json"
        self.plain_json_path.write_text(json.dumps({"entities": [{"name": "Order"}]}), encoding="utf-8")

        self.invalid_ttl_path = self.tmp_dir / "broken.ttl"
        self.invalid_ttl_path.write_text("@prefix : <broken", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_format_detection_and_loading(self) -> None:
        self.assertEqual(detect_ontology_format(self.ttl_path), "turtle")
        self.assertEqual(detect_ontology_format(self.owl_path), "xml")
        self.assertEqual(detect_ontology_format(self.jsonld_path), "json-ld")

        ttl_loaded = load_ontology(self.ttl_path)
        self.assertEqual(ttl_loaded.detected_format, "turtle")
        self.assertGreater(ttl_loaded.triple_count, 0)

        owl_loaded = load_ontology(self.owl_path)
        self.assertEqual(owl_loaded.detected_format, "xml")
        self.assertGreater(owl_loaded.triple_count, 0)

        jsonld_loaded = load_ontology(self.jsonld_path)
        self.assertEqual(jsonld_loaded.detected_format, "json-ld")
        self.assertGreater(jsonld_loaded.triple_count, 0)

    def test_plain_json_and_invalid_files_rejected(self) -> None:
        with self.assertRaises(OntologyLoadError):
            detect_ontology_format(self.plain_json_path)

        with self.assertRaises(OntologyLoadError):
            load_ontology(self.invalid_ttl_path)

        with self.assertRaises(OntologyLoadError):
            load_ontology(self.tmp_dir / "missing.ttl")

    def test_parser_extractions(self) -> None:
        loaded = load_ontology(self.ttl_path)
        summary = parse_ontology(loaded.graph)

        self.assertIn("ex", summary.namespaces)
        class_names = {c["name"] for c in summary.classes}
        self.assertTrue({"Metric", "Revenue", "Region"}.issubset(class_names))

        ind_names = {i["name"] for i in summary.individuals}
        self.assertIn("NorthAmerica", ind_names)

        obj_props = {p["name"] for p in summary.object_properties}
        self.assertIn("slicedBy", obj_props)

        data_props = {p["name"] for p in summary.data_properties}
        self.assertIn("currencyCode", data_props)

        ann_props = {p["name"] for p in summary.annotation_properties}
        self.assertIn("cubeName", ann_props)

        rel_predicates = {r["predicate_name"] for r in summary.relationships}
        self.assertTrue({"subClassOf", "slicedBy"}.issubset(rel_predicates))

    def test_sparql_queries_and_cube_validation(self) -> None:
        service = OntologyService.from_file(self.ttl_path)
        qs = service.query_service

        self.assertGreaterEqual(len(qs.get_classes()), 3)
        self.assertGreaterEqual(len(qs.get_individuals()), 1)
        self.assertGreaterEqual(len(qs.get_object_properties()), 1)
        self.assertGreaterEqual(len(qs.get_data_properties()), 1)
        self.assertGreaterEqual(len(qs.get_relationships()), 2)
        self.assertGreaterEqual(len(qs.get_cube_mapping_annotations()), 5)

        resolved = service.resolve_term("Total Sales")
        self.assertTrue(resolved["found"])
        rev_match = resolved["matches"][0]
        self.assertTrue(rev_match["cube_mapping"]["is_queryable"])
        self.assertTrue(rev_match["cube_mapping"]["is_valid"])
        self.assertEqual(
            rev_match["cube_mapping"]["annotations"]["joinKey"],
            ["tenant_id", "customer_id"],
        )

        # Fail-closed checks: missing isQueryable & securityContextKey
        incomplete = service.resolve_term("Incomplete Metric")
        self.assertTrue(incomplete["found"])
        inc_map = incomplete["matches"][0]["cube_mapping"]
        self.assertFalse(inc_map["is_queryable"])
        self.assertFalse(inc_map["is_valid"])
        self.assertIn("isQueryable", inc_map["missing_fields"])
        self.assertIn("securityContextKey", inc_map["missing_fields"])

        # Explicit isQueryable=false must fail closed
        denied = validate_cube_mapping(
            "http://example.org/test-ontology#Hidden",
            {"cubeName": "Orders", "measure": "x", "securityContextKey": "t", "isQueryable": "false"},
        )
        self.assertFalse(denied.is_queryable)
        self.assertFalse(denied.is_valid)


if __name__ == "__main__":
    unittest.main()
