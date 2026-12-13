"""Reusable SPARQL query service for RDFLib ontology graphs."""

from __future__ import annotations

import threading
from typing import Any

from rdflib import Graph, URIRef

from .ontology_config import CUBE_ANNOTATION_KEYS

# Process-wide RLock serializing RDFLib SPARQL parsing/execution across threads
# because rdflib.plugins.sparql.parser.Query uses a shared pyparsing grammar singleton.
_SPARQL_QUERY_LOCK = threading.RLock()


def _local_name(uri_or_str: str) -> str:
    if "#" in uri_or_str:
        return uri_or_str.rsplit("#", 1)[-1]
    return uri_or_str.rstrip("/").rsplit("/", 1)[-1]


def _escape_sparql_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


class OntologyQueryService:
    """Executes parameterized SPARQL queries against a loaded RDFLib Graph."""

    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    def run_sparql(self, query: str) -> list[dict[str, str]]:
        """Execute a SPARQL SELECT query thread-safely and return rows as string dicts."""
        with _SPARQL_QUERY_LOCK:
            result = self.graph.query(query)
            vars_list = [str(v) for v in (result.vars or [])]
            rows: list[dict[str, str]] = []
            for row in result:
                rows.append(
                    {
                        var: str(val) if val is not None else ""
                        for var, val in zip(vars_list, row)
                    }
                )
            return rows

    def search_concepts(self, term: str) -> list[dict[str, str]]:
        """1. Search ontology concepts by label, altLabel, comment, or IRI fragment."""
        needle = _escape_sparql_literal(term.strip().lower())
        if not needle:
            return []
        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>

        SELECT DISTINCT ?subject ?type ?label ?comment WHERE {{
            ?subject rdf:type ?type .
            FILTER(isIRI(?subject))
            FILTER(?type IN (owl:Class, rdfs:Class, owl:NamedIndividual, owl:ObjectProperty, owl:DatatypeProperty))
            OPTIONAL {{ ?subject rdfs:label ?rdfsLabel }}
            OPTIONAL {{ ?subject skos:prefLabel ?prefLabel }}
            OPTIONAL {{ ?subject skos:altLabel ?altLabel }}
            OPTIONAL {{ ?subject rdfs:comment ?comment }}
            BIND(COALESCE(?rdfsLabel, ?prefLabel, STRAFTER(STR(?subject), "#"), STR(?subject)) AS ?label)
            BIND(REPLACE(STR(?subject), "^.*[#/]([^#/]+)$", "$1") AS ?localName)
            FILTER(
                CONTAINS(LCASE(STR(?label)), "{needle}") ||
                CONTAINS(LCASE(STR(?localName)), "{needle}") ||
                (BOUND(?altLabel) && CONTAINS(LCASE(STR(?altLabel)), "{needle}")) ||
                (BOUND(?comment) && CONTAINS(LCASE(STR(?comment)), "{needle}"))
            )
        }}
        ORDER BY ?label
        """
        return self.run_sparql(query)

    def get_classes(self) -> list[dict[str, str]]:
        """2. Retrieve ontology classes."""
        query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?class ?label ?parent ?comment WHERE {
            ?class rdf:type ?clsType .
            FILTER(?clsType IN (owl:Class, rdfs:Class) && isIRI(?class))
            OPTIONAL { ?class rdfs:label ?label }
            OPTIONAL { ?class rdfs:subClassOf ?parent . FILTER(isIRI(?parent)) }
            OPTIONAL { ?class rdfs:comment ?comment }
        }
        ORDER BY ?class
        """
        return self.run_sparql(query)

    def get_individuals(self) -> list[dict[str, str]]:
        """3. Retrieve ontology individuals."""
        query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?individual ?type ?label WHERE {
            ?individual rdf:type owl:NamedIndividual .
            FILTER(isIRI(?individual))
            OPTIONAL { ?individual rdf:type ?type . FILTER(?type != owl:NamedIndividual) }
            OPTIONAL { ?individual rdfs:label ?label }
        }
        ORDER BY ?individual
        """
        return self.run_sparql(query)

    def get_relationships(self, subject_uri: str | None = None) -> list[dict[str, str]]:
        """4. Find semantic relationships (subClassOf and ObjectProperty links)."""
        subject_filter = ""
        if subject_uri:
            URIRef(subject_uri)  # Basic URI sanity check
            subject_filter = f"FILTER(?source = <{subject_uri}> || ?target = <{subject_uri}>)"

        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?source ?predicate ?target WHERE {{
            {{
                ?source rdfs:subClassOf ?target .
                BIND(rdfs:subClassOf AS ?predicate)
            }} UNION {{
                ?predicate rdf:type owl:ObjectProperty .
                ?predicate rdfs:domain ?source ;
                           rdfs:range ?target .
            }} UNION {{
                ?predicate rdf:type owl:ObjectProperty .
                ?source ?predicate ?target .
            }}
            FILTER(isIRI(?source) && isIRI(?target))
            {subject_filter}
        }}
        ORDER BY ?source ?predicate
        """
        return self.run_sparql(query)

    def get_object_properties(self) -> list[dict[str, str]]:
        """5. Retrieve OWL ObjectProperty definitions."""
        query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?property ?label ?domain ?range WHERE {
            ?property rdf:type owl:ObjectProperty .
            FILTER(isIRI(?property))
            OPTIONAL { ?property rdfs:label ?label }
            OPTIONAL { ?property rdfs:domain ?domain . FILTER(isIRI(?domain)) }
            OPTIONAL { ?property rdfs:range ?range . FILTER(isIRI(?range)) }
        }
        ORDER BY ?property
        """
        return self.run_sparql(query)

    def get_data_properties(self) -> list[dict[str, str]]:
        """6. Retrieve OWL DatatypeProperty definitions."""
        query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?property ?label ?domain ?range WHERE {
            ?property rdf:type owl:DatatypeProperty .
            FILTER(isIRI(?property))
            OPTIONAL { ?property rdfs:label ?label }
            OPTIONAL { ?property rdfs:domain ?domain . FILTER(isIRI(?domain)) }
            OPTIONAL { ?property rdfs:range ?range . FILTER(isIRI(?range)) }
        }
        ORDER BY ?property
        """
        return self.run_sparql(query)

    def get_cube_mapping_annotations(
        self,
        subject_uri: str | None = None,
    ) -> list[dict[str, str]]:
        """7. Find Cube mapping annotations by matching known Cube annotation local names."""
        key_names = ", ".join(f'"{k.lower()}"' for k in CUBE_ANNOTATION_KEYS)
        subject_clause = f"BIND(<{subject_uri}> AS ?subject)" if subject_uri else ""

        query = f"""
        SELECT DISTINCT ?subject ?predicate ?value WHERE {{
            {subject_clause}
            ?subject ?predicate ?value .
            FILTER(isIRI(?subject) && isIRI(?predicate))
            BIND(REPLACE(STR(?predicate), "^.*[#/]([^#/]+)$", "$1") AS ?localName)
            FILTER(LCASE(?localName) IN ({key_names}))
        }}
        ORDER BY ?subject ?predicate
        """
        rows = self.run_sparql(query)
        for row in rows:
            row["annotation_key"] = _local_name(row["predicate"])
        return rows

    def get_literal_properties(self, subject_uri: str) -> dict[str, str]:
        """Retrieve non-label/non-comment literal assertions for a subject."""
        URIRef(subject_uri)
        lit_query = f"""
        SELECT DISTINCT ?predicate ?value WHERE {{
            <{subject_uri}> ?predicate ?value .
            FILTER(isLiteral(?value))
            FILTER(?predicate NOT IN (
                <http://www.w3.org/2000/01/rdf-schema#label>,
                <http://www.w3.org/2000/01/rdf-schema#comment>
            ))
        }}
        ORDER BY ?predicate
        """
        return {
            _local_name(row["predicate"]): row["value"]
            for row in self.run_sparql(lit_query)
        }

    def resolve_business_term(self, term: str) -> dict[str, Any]:
        """8. Resolve a business term to matching concepts, relationships, literals, and Cube annotations."""
        concepts = self.search_concepts(term)
        resolved: list[dict[str, Any]] = []
        for concept in concepts:
            uri = concept["subject"]
            resolved.append(
                {
                    "subject": uri,
                    "type": concept.get("type", ""),
                    "label": concept.get("label", ""),
                    "comment": concept.get("comment", ""),
                    "relationships": self.get_relationships(uri),
                    "data_properties": self.get_literal_properties(uri),
                    "cube_annotations": self.get_cube_mapping_annotations(uri),
                }
            )
        return {
            "query": term,
            "match_count": len(resolved),
            "matches": resolved,
            "sparql_queries": [
                "search_concepts",
                "get_relationships",
                "get_literal_properties",
                "get_cube_mapping_annotations",
            ],
        }

    def _resolve_subject_uri(self, name_or_uri: str) -> str:
        """Resolve a local name, CURIE (`:Name`), or full IRI against the graph."""
        cleaned = name_or_uri.strip()
        if cleaned.startswith(("http://", "https://", "urn:")):
            URIRef(cleaned)
            return cleaned
        if cleaned.startswith(":"):
            cleaned = cleaned[1:]
        for prefix, ns in self.graph.namespaces():
            if prefix == "":
                return f"{ns}{cleaned}"
        # Fallback: scan subjects whose local name matches
        for subj in self.graph.subjects():
            if isinstance(subj, URIRef) and _local_name(str(subj)) == cleaned:
                return str(subj)
        return cleaned

    def get_subclasses(self, parent_name_or_uri: str | None = None) -> list[dict[str, str]]:
        """Retrieve RDFS subClassOf hierarchy, optionally filtered by parent class."""
        parent_filter = ""
        if parent_name_or_uri:
            parent_uri = self._resolve_subject_uri(parent_name_or_uri)
            parent_filter = f"FILTER(?parent = <{parent_uri}>)"

        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?class ?label ?parent ?parentLabel ?comment WHERE {{
            ?class rdf:type owl:Class ;
                   rdfs:subClassOf ?parent .
            FILTER(isIRI(?class) && isIRI(?parent))
            {parent_filter}
            OPTIONAL {{ ?class rdfs:label ?label }}
            OPTIONAL {{ ?parent rdfs:label ?parentLabel }}
            OPTIONAL {{ ?class rdfs:comment ?comment }}
        }}
        ORDER BY ?parent ?class
        """
        return self.run_sparql(query)

    def get_individuals_by_class(self, class_name_or_uri: str) -> list[dict[str, str]]:
        """Retrieve owl:NamedIndividual instances of a given OWL class."""
        class_uri = self._resolve_subject_uri(class_name_or_uri)
        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?individual ?label ?comment WHERE {{
            ?individual rdf:type owl:NamedIndividual ;
                        rdf:type <{class_uri}> .
            FILTER(isIRI(?individual))
            OPTIONAL {{ ?individual rdfs:label ?label }}
            OPTIONAL {{ ?individual rdfs:comment ?comment }}
        }}
        ORDER BY ?individual
        """
        return self.run_sparql(query)

    def get_individual_details(self, individual_name_or_uri: str) -> dict[str, Any]:
        """Retrieve types, datatype literals, outgoing links, and incoming links for an individual."""
        subj_uri = self._resolve_subject_uri(individual_name_or_uri)

        meta_query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?type ?label ?comment WHERE {{
            <{subj_uri}> rdf:type ?type .
            FILTER(?type != owl:NamedIndividual && isIRI(?type))
            OPTIONAL {{ <{subj_uri}> rdfs:label ?label }}
            OPTIONAL {{ <{subj_uri}> rdfs:comment ?comment }}
        }}
        """
        meta_rows = self.run_sparql(meta_query)

        lit_query = f"""
        SELECT DISTINCT ?predicate ?value WHERE {{
            <{subj_uri}> ?predicate ?value .
            FILTER(isLiteral(?value))
            FILTER(?predicate NOT IN (
                <http://www.w3.org/2000/01/rdf-schema#label>,
                <http://www.w3.org/2000/01/rdf-schema#comment>
            ))
        }}
        ORDER BY ?predicate
        """
        data_properties = {
            _local_name(row["predicate"]): row["value"]
            for row in self.run_sparql(lit_query)
        }

        out_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

        SELECT DISTINCT ?predicate ?target ?targetLabel WHERE {{
            <{subj_uri}> ?predicate ?target .
            FILTER(isIRI(?target) && ?predicate != rdf:type)
            OPTIONAL {{ ?target rdfs:label ?targetLabel }}
        }}
        ORDER BY ?predicate ?target
        """
        outgoing = [
            {
                "predicate": row["predicate"],
                "predicate_name": _local_name(row["predicate"]),
                "target": row["target"],
                "target_name": _local_name(row["target"]),
                "target_label": row.get("targetLabel", ""),
            }
            for row in self.run_sparql(out_query)
        ]

        in_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

        SELECT DISTINCT ?source ?sourceLabel ?predicate WHERE {{
            ?source ?predicate <{subj_uri}> .
            FILTER(isIRI(?source) && ?predicate != rdf:type)
            OPTIONAL {{ ?source rdfs:label ?sourceLabel }}
        }}
        ORDER BY ?predicate ?source
        """
        incoming = [
            {
                "source": row["source"],
                "source_name": _local_name(row["source"]),
                "source_label": row.get("sourceLabel", ""),
                "predicate": row["predicate"],
                "predicate_name": _local_name(row["predicate"]),
            }
            for row in self.run_sparql(in_query)
        ]

        return {
            "uri": subj_uri,
            "name": _local_name(subj_uri),
            "label": meta_rows[0].get("label", "") if meta_rows else "",
            "comment": meta_rows[0].get("comment", "") if meta_rows else "",
            "types": [row["type"] for row in meta_rows if row.get("type")],
            "data_properties": data_properties,
            "outgoing_links": outgoing,
            "incoming_links": incoming,
        }

    def get_cube_annotated_classes(self) -> list[dict[str, Any]]:
        """Retrieve all OWL classes carrying Cube mapping annotations."""
        key_names = ", ".join(f'"{k.lower()}"' for k in CUBE_ANNOTATION_KEYS)
        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?subject ?label ?parent ?predicate ?value WHERE {{
            ?subject rdf:type owl:Class .
            ?subject ?predicate ?value .
            FILTER(isIRI(?subject) && isIRI(?predicate))
            BIND(REPLACE(STR(?predicate), "^.*[#/]([^#/]+)$", "$1") AS ?localName)
            FILTER(LCASE(?localName) IN ({key_names}))
            OPTIONAL {{ ?subject rdfs:label ?label }}
            OPTIONAL {{ ?subject rdfs:subClassOf ?parent . FILTER(isIRI(?parent)) }}
        }}
        ORDER BY ?subject ?predicate
        """
        return self._group_cube_annotation_rows(self.run_sparql(query), subject_kind="class")

    def get_cube_annotated_properties(self) -> list[dict[str, Any]]:
        """Retrieve all OWL DatatypeProperties carrying Cube mapping annotations."""
        key_names = ", ".join(f'"{k.lower()}"' for k in CUBE_ANNOTATION_KEYS)
        query = f"""
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT ?subject ?label ?domain ?range ?predicate ?value WHERE {{
            ?subject rdf:type owl:DatatypeProperty .
            ?subject ?predicate ?value .
            FILTER(isIRI(?subject) && isIRI(?predicate))
            BIND(REPLACE(STR(?predicate), "^.*[#/]([^#/]+)$", "$1") AS ?localName)
            FILTER(LCASE(?localName) IN ({key_names}))
            OPTIONAL {{ ?subject rdfs:label ?label }}
            OPTIONAL {{ ?subject rdfs:domain ?domain . FILTER(isIRI(?domain)) }}
            OPTIONAL {{ ?subject rdfs:range ?range . FILTER(isIRI(?range)) }}
        }}
        ORDER BY ?subject ?predicate
        """
        return self._group_cube_annotation_rows(self.run_sparql(query), subject_kind="datatype_property")

    def _group_cube_annotation_rows(
        self,
        rows: list[dict[str, str]],
        subject_kind: str,
    ) -> list[dict[str, Any]]:
        key_lookup = {k.lower(): k for k in CUBE_ANNOTATION_KEYS}
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            subj = row["subject"]
            if subj not in grouped:
                entry: dict[str, Any] = {
                    "uri": subj,
                    "name": _local_name(subj),
                    "kind": subject_kind,
                    "label": row.get("label", "") or _local_name(subj),
                    "annotations": {},
                }
                if "parent" in row and row["parent"]:
                    entry["parent"] = row["parent"]
                    entry["parent_name"] = _local_name(row["parent"])
                if "domain" in row and row["domain"]:
                    entry["domain"] = row["domain"]
                    entry["domain_name"] = _local_name(row["domain"])
                if "range" in row and row["range"]:
                    entry["range"] = row["range"]
                grouped[subj] = entry

            local = _local_name(row["predicate"]).lower()
            canonical = key_lookup.get(local, _local_name(row["predicate"]))
            grouped[subj]["annotations"][canonical] = row["value"]

        return list(grouped.values())

    def query_manufacturing_to_warranty_trace(
        self,
        batch_or_product: str | None = None,
    ) -> list[dict[str, str]]:
        """Execute a cross-domain SPARQL trace across Manufacturing, Quality, Engineering, Supply Chain, and Finance."""
        base_ns = ""
        for prefix, ns in self.graph.namespaces():
            if prefix == "":
                base_ns = str(ns)
                break
        if not base_ns:
            base_ns = "https://example.org/ontology/automotive-enterprise-intelligence#"

        filter_clause = ""
        if batch_or_product:
            needle = _escape_sparql_literal(batch_or_product.strip().lower())
            filter_clause = f"""
            FILTER(
                CONTAINS(LCASE(STR(?batch)), "{needle}") ||
                CONTAINS(LCASE(STR(?product)), "{needle}") ||
                (BOUND(?batchNumber) && CONTAINS(LCASE(STR(?batchNumber)), "{needle}")) ||
                (BOUND(?productName) && CONTAINS(LCASE(STR(?productName)), "{needle}"))
            )
            """

        query = f"""
        PREFIX :     <{base_ns}>
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl:  <http://www.w3.org/2002/07/owl#>

        SELECT DISTINCT
            ?batch ?batchNumber ?product ?productName
            ?line ?plant ?plantName ?country ?region
            ?productionCostAmount ?materialCostAmount
            ?inspection ?inspectionID ?defectRate
            ?defect ?defectType ?defectSeverity
            ?component ?supplier
            ?failureMode ?feature ?validationTest ?testStatus
            ?correctiveAction
            ?purchaseOrder ?purchaseOrderID ?customer ?shipment ?revenueAmount
            ?warrantyClaim ?warrantyAmount
        WHERE {{
            ?batch rdf:type :ProductionBatch ;
                   :producesProduct ?product .
            OPTIONAL {{ ?batch :batchNumber ?batchNumber }}
            OPTIONAL {{ ?product :productName ?productName }}
            OPTIONAL {{
                ?batch :producedOn ?line .
                ?line :atPlant ?plant .
                OPTIONAL {{ ?plant :plantName ?plantName }}
                OPTIONAL {{
                    ?plant :locatedIn ?country .
                    OPTIONAL {{ ?country :inRegion ?region }}
                }}
            }}
            OPTIONAL {{
                ?batch :hasProductionCost ?cost .
                OPTIONAL {{ ?cost :productionCost ?productionCostAmount }}
                OPTIONAL {{ ?cost :materialCost ?materialCostAmount }}
            }}
            OPTIONAL {{
                ?batch :inspectedThrough ?inspection .
                OPTIONAL {{ ?inspection :inspectionID ?inspectionID }}
                OPTIONAL {{ ?inspection :defectRate ?defectRate }}
                OPTIONAL {{
                    ?inspection :identifiesDefect ?defect .
                    OPTIONAL {{ ?defect :defectType ?defectType }}
                    OPTIONAL {{ ?defect :severity ?defectSeverity }}
                    OPTIONAL {{
                        ?defect :affectsComponent ?component .
                        OPTIONAL {{ ?component :suppliedBy ?supplier }}
                    }}
                    OPTIONAL {{
                        ?defect :hasFailureMode ?failureMode .
                        OPTIONAL {{
                            ?failureMode :linkedToFeature ?feature .
                            OPTIONAL {{
                                ?feature :validatedBy ?validationTest .
                                OPTIONAL {{ ?validationTest :testStatus ?testStatus }}
                            }}
                        }}
                    }}
                    OPTIONAL {{ ?defect :triggersAction ?correctiveAction }}
                }}
            }}
            OPTIONAL {{
                ?purchaseOrder :ordersProduct ?product .
                OPTIONAL {{ ?purchaseOrder :purchaseOrderID ?purchaseOrderID }}
                OPTIONAL {{ ?customer :placedBy ?purchaseOrder }}
                OPTIONAL {{ ?purchaseOrder :fulfilledThrough ?shipment }}
                OPTIONAL {{
                    ?purchaseOrder :generatesRevenue ?revenue .
                    OPTIONAL {{ ?revenue :revenueAmount ?revenueAmount }}
                }}
            }}
            OPTIONAL {{
                ?warrantyClaim :associatedWith ?product .
                OPTIONAL {{ ?warrantyClaim :warrantyAmount ?warrantyAmount }}
            }}
            {filter_clause}
        }}
        ORDER BY ?batch ?defect ?purchaseOrder
        """
        return self.run_sparql(query)

    def query_braking_diagnostic_evidence(self) -> list[dict[str, Any]]:
        """Retrieve fault hypotheses, supportedBy readings, requiresInspection components, and ECU codes via fast SPARQL."""
        hyp_list_query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

        SELECT DISTINCT ?hypothesis ?label WHERE {
            ?hypothesis rdf:type ?hypClass .
            FILTER(isIRI(?hypothesis) && isIRI(?hypClass))
            FILTER(CONTAINS(LCASE(STR(?hypClass)), "fault_hypothesis"))
            OPTIONAL { ?hypothesis rdfs:label ?label }
        }
        ORDER BY ?hypothesis
        """
        code_list_query = """
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>

        SELECT DISTINCT ?code ?codeValue WHERE {
            ?ecu ?pCode ?code .
            FILTER(isIRI(?code) && CONTAINS(LCASE(STR(?pCode)), "producescode"))
            OPTIONAL {
                ?code ?pVal ?codeValue .
                FILTER(CONTAINS(LCASE(STR(?pVal)), "diagnosticcodevalue"))
            }
        }
        ORDER BY ?code
        """
        conf_meta_query = """
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT DISTINCT ?comment WHERE {
            ?prop rdfs:comment ?comment .
            FILTER(isIRI(?prop) && CONTAINS(LCASE(STR(?prop)), "hypothesisconfidence"))
        }
        LIMIT 1
        """
        hyp_rows = self.run_sparql(hyp_list_query)
        if not hyp_rows:
            return []
        code_rows = self.run_sparql(code_list_query)
        code_value_by_name: dict[str, str] = {}
        for r in code_rows:
            c_uri = r.get("code", "")
            if c_uri:
                c_name = _local_name(c_uri)
                code_value_by_name[c_name] = r.get("codeValue") or c_name

        conf_rows = self.run_sparql(conf_meta_query)
        conf_interpretation = (
            conf_rows[0]["comment"]
            if conf_rows and conf_rows[0].get("comment")
            else "Ontology-defined illustrative diagnostic score (0.0 to 1.0) for ranking hypotheses; not a validated statistical probability."
        )

        reading_literals: dict[str, dict[str, str]] = {}
        results: list[dict[str, Any]] = []
        for h in hyp_rows:
            hyp_uri = h.get("hypothesis", "")
            if not hyp_uri:
                continue
            hyp_id = _local_name(hyp_uri)
            details = self.get_individual_details(hyp_uri)
            props = details.get("data_properties", {})

            supported_readings: list[str] = []
            req_components: list[str] = []
            explicit_codes: list[str] = []
            triple_evidence: list[str] = []
            rdf_triples: list[dict[str, str]] = []

            for link in details.get("outgoing_links", []):
                pname = link.get("predicate_name", "")
                pname_low = pname.lower()
                tname = link.get("target_name", "")
                if not tname:
                    continue
                if pname_low == "supportedby" and tname not in supported_readings:
                    supported_readings.append(tname)
                    triple_evidence.append(f"{hyp_id} --supportedBy--> {tname}")
                    rdf_triples.append({"subject": hyp_id, "predicate": pname, "object": tname})
                elif pname_low == "requiresinspection" and tname not in req_components:
                    req_components.append(tname)
                    triple_evidence.append(f"{hyp_id} --requiresInspection--> {tname}")
                    rdf_triples.append({"subject": hyp_id, "predicate": pname, "object": tname})

            for link in details.get("incoming_links", []):
                pname = link.get("predicate_name", "")
                pname_low = pname.lower()
                sname = link.get("source_name", "")
                if not sname:
                    continue
                if pname_low == "supportedby" and sname not in supported_readings:
                    supported_readings.append(sname)
                    triple_evidence.append(f"{sname} --supportedBy--> {hyp_id}")
                    rdf_triples.append({"subject": sname, "predicate": pname, "object": hyp_id})
                elif pname_low == "requiresinspection" and sname not in req_components:
                    req_components.append(sname)
                    triple_evidence.append(f"{sname} --requiresInspection--> {hyp_id}")
                    rdf_triples.append({"subject": sname, "predicate": pname, "object": hyp_id})
                elif pname_low == "indicatesfault":
                    code_val = code_value_by_name.get(sname, sname)
                    if code_val not in explicit_codes:
                        explicit_codes.append(code_val)
                    triple_evidence.append(f"{sname} --indicatesFault--> {hyp_id}")
                    rdf_triples.append({"subject": sname, "predicate": pname, "object": hyp_id})

            reading_details: list[str] = []
            for r_name in supported_readings:
                if r_name not in reading_literals:
                    r_uri = self._resolve_subject_uri(r_name)
                    reading_literals[r_name] = self.get_literal_properties(r_uri)
                lits = reading_literals[r_name]
                if lits:
                    kv = ", ".join(f"{k}={v}" for k, v in lits.items() if k != "readingTimestamp")
                    reading_details.append(f"{r_name} ({kv})" if kv else r_name)
                else:
                    reading_details.append(r_name)

            inspection_status = props.get("inspectionStatus", "unavailable")
            root_cause_confirmed = (
                inspection_status not in {"unavailable", "Inspection_Required_Not_Confirmed"}
                and "confirmed" in inspection_status.lower()
                and "not_confirmed" not in inspection_status.lower()
            )
            missing_evidence: list[str] = []
            if not explicit_codes:
                missing_evidence.append("No explicit indicatesFault diagnostic code in ontology")
            if not supported_readings:
                missing_evidence.append("No supportedBy sensor reading in ontology")
            if not req_components:
                missing_evidence.append("No requiresInspection component in ontology")
            if not root_cause_confirmed:
                missing_evidence.append(f"Physical inspection required ({inspection_status})")

            results.append(
                {
                    "hypothesis_id": hyp_id,
                    "uri": hyp_uri,
                    "label": h.get("label") or details.get("label") or hyp_id,
                    "evidence_source": "rdflib_sparql (explicit_ontology_triples)",
                    "evidence_classifications": {
                        "rdf_links": "explicit_ontology_relationship" if (supported_readings or req_components or explicit_codes) else "unavailable",
                        "literal_values": "literal_ontology_evidence" if props else "unavailable",
                        "diagnostic_codes": "explicit_ontology_relationship" if explicit_codes else "unavailable",
                    },
                    "confidence": props.get("hypothesisConfidence", "unavailable"),
                    "confidence_interpretation": conf_interpretation,
                    "severity": props.get("faultSeverity", "unavailable"),
                    "inspection_status": inspection_status,
                    "root_cause_confirmed": root_cause_confirmed,
                    "description": props.get("diagnosticDescription", "unavailable"),
                    "supported_by_readings": supported_readings,
                    "supporting_sensor_readings": reading_details or ["unavailable"],
                    "requires_inspection_components": req_components or ["unavailable"],
                    "diagnostic_codes": explicit_codes or ["unavailable"],
                    "diagnostic_code_association_type": (
                        "explicit_ontology_relationship" if explicit_codes else "unavailable"
                    ),
                    "missing_evidence": missing_evidence,
                    "rdf_triples": rdf_triples,
                    "triple_evidence": triple_evidence or ["unavailable"],
                }
            )
        return results

    def query_scenario_evidence(self) -> list[dict[str, Any]]:
        """Retrieve Failure_Event scenario individuals and report explicit vs derived vs missing links."""
        scen_query = """
        PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

        SELECT DISTINCT ?scenario ?label WHERE {
            ?scenario rdf:type ?cls .
            FILTER(isIRI(?scenario) && isIRI(?cls))
            FILTER(CONTAINS(LCASE(STR(?cls)), "failure_event"))
            OPTIONAL { ?scenario rdfs:label ?label }
        }
        ORDER BY ?scenario
        """
        rows = self.run_sparql(scen_query)
        scenarios: list[dict[str, Any]] = []
        for r in rows:
            uri = r.get("scenario", "")
            if not uri:
                continue
            sid = _local_name(uri)
            details = self.get_individual_details(uri)
            props = details.get("data_properties", {})
            explicit_links = details.get("outgoing_links", []) + details.get("incoming_links", [])
            missing_rels: list[str] = []
            if not explicit_links:
                missing_rels.append(
                    f"{sid} has no direct outgoing or incoming object-property links to Fault_Hypothesis or Sensor_Reading in the ontology."
                )
            derived_obs: list[str] = []
            if props.get("actualBrakePressure") and props.get("pedalPosition"):
                derived_obs.append(
                    f"Derived observation: scenario literals (actualBrakePressure={props['actualBrakePressure']}, "
                    f"expectedBrakePressure={props.get('expectedBrakePressure', 'unavailable')}, "
                    f"pedalPosition={props['pedalPosition']}, vehicleSpeed={props.get('vehicleSpeed', 'unavailable')}) "
                    "numerically align with Reading_Brake_Pressure and Reading_Brake_Pedal_Position, "
                    "but no explicit RDF link connects the scenario individual to hypotheses."
                )
            scenarios.append(
                {
                    "scenario_id": sid,
                    "uri": uri,
                    "label": r.get("label") or details.get("label") or sid,
                    "literal_evidence_type": "literal_ontology_evidence" if props else "unavailable",
                    "literal_properties": props,
                    "explicit_relationship_count": len(explicit_links),
                    "derived_observations": derived_obs,
                    "derived_observation_type": "derived_observation" if derived_obs else "unavailable",
                    "missing_relationships": missing_rels,
                }
            )
        return scenarios

    def trace_cross_domain_chain(
        self,
        start_name_or_uri: str,
        max_depth: int = 6,
        max_nodes: int | None = None,
        max_edges: int | None = None,
    ) -> dict[str, Any]:
        """Traverse ObjectProperty links (bidirectional) from a starting individual with optional depth and size bounds."""
        start_uri = self._resolve_subject_uri(start_name_or_uri)
        visited: set[str] = {start_uri}
        frontier: list[str] = [start_uri]
        edges: list[dict[str, str]] = []
        nodes: dict[str, dict[str, Any]] = {}

        for depth in range(max_depth):
            if not frontier or (max_nodes is not None and len(nodes) >= max_nodes):
                break
            next_frontier: list[str] = []
            for current in frontier:
                if max_nodes is not None and len(nodes) >= max_nodes:
                    break
                details = self.get_individual_details(current)
                nodes[current] = {
                    "uri": current,
                    "name": details["name"],
                    "label": details["label"],
                    "types": [_local_name(t) for t in details["types"]],
                    "data_properties": details.get("data_properties", {}),
                    "depth": depth,
                }
                for link in details["outgoing_links"]:
                    target = link["target"]
                    edges.append(
                        {
                            "source": current,
                            "source_name": _local_name(current),
                            "predicate": link["predicate_name"],
                            "direction": "outgoing",
                            "target": target,
                            "target_name": link["target_name"],
                        }
                    )
                    if target not in visited and (max_nodes is None or len(visited) < max_nodes):
                        visited.add(target)
                        next_frontier.append(target)

                for link in details["incoming_links"]:
                    source = link["source"]
                    edges.append(
                        {
                            "source": source,
                            "source_name": link["source_name"],
                            "predicate": link["predicate_name"],
                            "direction": "incoming",
                            "target": current,
                            "target_name": _local_name(current),
                        }
                    )
                    if source not in visited and (max_nodes is None or len(visited) < max_nodes):
                        visited.add(source)
                        next_frontier.append(source)
            frontier = next_frontier

        # Ensure final frontier nodes are also recorded up to max_nodes
        for remaining in frontier:
            if max_nodes is not None and len(nodes) >= max_nodes:
                break
            if remaining not in nodes:
                details = self.get_individual_details(remaining)
                nodes[remaining] = {
                    "uri": remaining,
                    "name": details["name"],
                    "label": details["label"],
                    "types": [_local_name(t) for t in details["types"]],
                    "data_properties": details.get("data_properties", {}),
                    "depth": max_depth,
                }

        # Deduplicate edges while preserving order
        seen_edges: set[tuple[str, str, str]] = set()
        unique_edges: list[dict[str, str]] = []
        for edge in edges:
            key = (edge["source"], edge["predicate"], edge["target"])
            if key not in seen_edges:
                seen_edges.add(key)
                unique_edges.append(edge)

        total_unique_edges = len(unique_edges)
        truncated = max_edges is not None and total_unique_edges > max_edges
        bounded_edges = unique_edges[:max_edges] if max_edges is not None else unique_edges

        domains_reached = sorted(
            {
                t
                for node in nodes.values()
                for t in node.get("types", [])
            }
        )

        return {
            "start_uri": start_uri,
            "start_name": _local_name(start_uri),
            "max_depth": max_depth,
            "node_count": len(nodes),
            "edge_count": len(bounded_edges),
            "total_edges_discovered": total_unique_edges,
            "edges_truncated": truncated,
            "types_reached": domains_reached,
            "nodes": list(nodes.values()),
            "edges": bounded_edges,
        }
