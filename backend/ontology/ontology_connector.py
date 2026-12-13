"""Read-only RDFLib connector for the locally exported Valeo Ontology Studio Turtle file."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from .ontology_config import AUTOMOTIVE_ONTOLOGY_NS, DEFAULT_ONTOLOGY_PATH
from .ontology_loader import LoadedOntology, load_ontology
from .ontology_parser import extract_namespaces
from .ontology_query import OntologyQueryService

_SHARED_CONNECTOR_LOCK = threading.RLock()
_SHARED_CONNECTOR: "OntologyConnector | None" = None


class OntologyConnector:
    """Manages a thread-safe, read-only RDFLib graph connection to a local ontology export."""

    def __init__(
        self,
        file_path: str | Path | None = None,
        rdf_format: str | None = None,
    ) -> None:
        self.file_path = Path(file_path) if file_path is not None else DEFAULT_ONTOLOGY_PATH
        self.rdf_format = rdf_format
        self._lock = threading.RLock()
        self._loaded: LoadedOntology | None = None
        self._query_service: OntologyQueryService | None = None
        self._cached_metadata: dict[str, Any] | None = None
        self._cached_health: dict[str, Any] | None = None

    def connect(self, force_reload: bool = False) -> LoadedOntology:
        """Load (or return cached) RDFLib graph from the configured ontology file."""
        with self._lock:
            if self._loaded is None or force_reload:
                self._loaded = load_ontology(self.file_path, rdf_format=self.rdf_format)
                self._query_service = OntologyQueryService(self._loaded.graph)
                self._cached_metadata = None
                self._cached_health = None
            return self._loaded

    @property
    def loaded(self) -> LoadedOntology:
        """Return the active LoadedOntology, connecting lazily if needed."""
        return self.connect()

    @property
    def graph(self) -> Graph:
        """Return the active RDFLib Graph."""
        return self.loaded.graph

    @property
    def query_service(self) -> OntologyQueryService:
        """Return an OntologyQueryService bound to the active RDFLib Graph."""
        with self._lock:
            if self._query_service is None:
                self.connect()
            assert self._query_service is not None
            return self._query_service

    @property
    def base_namespace(self) -> str:
        """Discover the default ontology namespace URI from the loaded graph."""
        namespaces = extract_namespaces(self.graph)
        if "" in namespaces and namespaces[""]:
            return namespaces[""]
        for ont in self.graph.subjects(RDF.type, OWL.Ontology):
            if isinstance(ont, URIRef):
                text = str(ont)
                return text if text.endswith(("#", "/")) else f"{text}#"
        return AUTOMOTIVE_ONTOLOGY_NS

    def resolve_uri(self, name_or_uri: str) -> URIRef:
        """Resolve a local name, CURIE (`:Name`), or full IRI to a URIRef."""
        cleaned = name_or_uri.strip()
        if cleaned.startswith(("http://", "https://", "urn:")):
            return URIRef(cleaned)
        if cleaned.startswith(":"):
            cleaned = cleaned[1:]
        return URIRef(f"{self.base_namespace}{cleaned}")

    def get_ontology_metadata(self) -> dict[str, Any]:
        """Return cached metadata about the loaded owl:Ontology and graph statistics."""
        with self._lock:
            if self._cached_metadata is not None:
                return self._cached_metadata

            g = self.graph
            ontology_iris = [
                str(s) for s in g.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)
            ]
            primary_iri = ontology_iris[0] if ontology_iris else ""
            label = ""
            comment = ""
            if primary_iri:
                subj = URIRef(primary_iri)
                labels = [str(o) for o in g.objects(subj, RDFS.label)]
                comments = [str(o) for o in g.objects(subj, RDFS.comment)]
                label = labels[0] if labels else ""
                comment = comments[0] if comments else ""

            self._cached_metadata = {
                "source_path": str(self.loaded.source_path),
                "detected_format": self.loaded.detected_format,
                "triple_count": self.loaded.triple_count,
                "ontology_iri": primary_iri,
                "base_namespace": self.base_namespace,
                "label": label,
                "comment": comment,
                "namespaces": extract_namespaces(g),
            }
            return self._cached_metadata

    def health_check(self) -> dict[str, Any]:
        """Verify that the local ontology graph is loaded and populated (cached read-only)."""
        with self._lock:
            if self._cached_health is not None:
                return self._cached_health

            loaded = self.connect()
            qs = self.query_service
            classes = qs.get_classes()
            individuals = qs.get_individuals()
            object_properties = qs.get_object_properties()
            data_properties = qs.get_data_properties()
            self._cached_health = {
                "status": "ok" if loaded.triple_count > 0 else "empty",
                "source_path": str(loaded.source_path),
                "detected_format": loaded.detected_format,
                "triple_count": loaded.triple_count,
                "class_count": len(classes),
                "individual_count": len(individuals),
                "object_property_count": len(object_properties),
                "data_property_count": len(data_properties),
            }
            return self._cached_health


def get_shared_ontology_connector(force_reload: bool = False) -> OntologyConnector:
    """Return the process-wide thread-safe OntologyConnector singleton."""
    global _SHARED_CONNECTOR
    with _SHARED_CONNECTOR_LOCK:
        if _SHARED_CONNECTOR is None or force_reload:
            connector = OntologyConnector()
            connector.connect(force_reload=force_reload)
            _SHARED_CONNECTOR = connector
        return _SHARED_CONNECTOR


def reset_shared_ontology_connector() -> None:
    """Reset the shared OntologyConnector singleton (primarily for concurrency tests)."""
    global _SHARED_CONNECTOR
    with _SHARED_CONNECTOR_LOCK:
        _SHARED_CONNECTOR = None


def set_shared_ontology_source(
    file_path: str | Path | None = None,
    rdf_format: str | None = None,
) -> OntologyConnector:
    """Atomically validate, load, and swap the active shared OntologyConnector."""
    global _SHARED_CONNECTOR
    candidate = OntologyConnector(file_path=file_path, rdf_format=rdf_format)
    candidate.connect(force_reload=True)
    candidate.health_check()
    candidate.get_ontology_metadata()
    with _SHARED_CONNECTOR_LOCK:
        _SHARED_CONNECTOR = candidate
        return _SHARED_CONNECTOR
