"""High-level Ontology Service combining loading, parsing, SPARQL, and validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .cube_semantic_mapper import CubeSemanticMapper
from .ontology_config import DEFAULT_ONTOLOGY_PATH
from .ontology_loader import LoadedOntology, load_ontology
from .ontology_parser import ParsedOntologySummary, parse_ontology
from .ontology_query import OntologyQueryService
from .ontology_validator import (
    CubeMappingValidationResult,
    extract_cube_annotations_for_subject,
    validate_cube_mapping,
    validate_ontology_graph,
)


class OntologyService:
    """Unified interface for inspecting and querying a loaded RDF/OWL ontology."""

    def __init__(self, loaded: LoadedOntology) -> None:
        self.loaded = loaded
        self.graph = loaded.graph
        self.query_service = OntologyQueryService(loaded.graph)
        self.cube_mapper = CubeSemanticMapper(loaded.graph)
        self._summary: ParsedOntologySummary | None = None

    @classmethod
    def from_default_export(cls) -> "OntologyService":
        """Load the default locally exported Valeo Ontology Studio Turtle file."""
        return cls.from_file(DEFAULT_ONTOLOGY_PATH, rdf_format="turtle")

    @classmethod
    def from_file(
        cls,
        file_path: str | Path,
        rdf_format: str | None = None,
    ) -> "OntologyService":
        """Load an ontology export (OWL, TTL, JSON-LD) read-only and build the service."""
        loaded = load_ontology(file_path=file_path, rdf_format=rdf_format)
        return cls(loaded)

    def summary(self) -> ParsedOntologySummary:
        """Return parsed namespaces, classes, individuals, properties, and relationships."""
        if self._summary is None:
            self._summary = parse_ontology(self.graph)
        return self._summary

    def validate(self, require_security_context: bool = True) -> dict[str, Any]:
        """Validate graph structure and Cube mapping completeness (fail-closed)."""
        return validate_ontology_graph(
            self.graph,
            require_security_context=require_security_context,
        )

    def resolve_term(
        self,
        business_term: str,
        require_security_context: bool = True,
    ) -> dict[str, Any]:
        """Resolve a business term via SPARQL and attach fail-closed Cube validation."""
        raw = self.query_service.resolve_business_term(business_term)
        enriched_matches: list[dict[str, Any]] = []

        from rdflib import URIRef

        for match in raw["matches"]:
            uri = match["subject"]
            annotations = extract_cube_annotations_for_subject(self.graph, URIRef(uri))
            validation: CubeMappingValidationResult = validate_cube_mapping(
                subject_uri=uri,
                annotations=annotations,
                require_security_context=require_security_context,
            )
            enriched_matches.append(
                {
                    **match,
                    "cube_mapping": {
                        "annotations": validation.annotations,
                        "is_queryable": validation.is_queryable,
                        "is_valid": validation.is_valid,
                        "has_security_context": validation.has_security_context,
                        "missing_fields": validation.missing_fields,
                        "warnings": validation.warnings,
                    },
                }
            )

        return {
            "found": len(enriched_matches) > 0,
            "query": business_term,
            "match_count": len(enriched_matches),
            "matches": enriched_matches,
        }
