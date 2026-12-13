"""Ontology file format detection and read-only RDFLib Graph loading."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rdflib import Graph

from .ontology_config import SUPPORTED_RDF_EXTENSIONS


class OntologyLoadError(Exception):
    """Raised when an ontology file is missing, invalid, or unsupported."""


@dataclass(frozen=True)
class LoadedOntology:
    """Container for a loaded RDFLib graph and its source metadata."""

    source_path: Path
    detected_format: str
    graph: Graph
    triple_count: int


def _is_json_ld(payload: Any) -> bool:
    """Return True if a parsed JSON structure looks like JSON-LD."""
    if isinstance(payload, dict):
        return "@context" in payload or "@graph" in payload or "@id" in payload
    if isinstance(payload, list):
        return any(
            isinstance(item, dict) and ("@context" in item or "@id" in item or "@type" in item)
            for item in payload
        )
    return False


def detect_ontology_format(file_path: str | Path) -> str:
    """Detect the RDF serialization format for an ontology export file.

    Supports:
    - `.ttl` / `.turtle` -> `turtle`
    - `.owl` / `.rdf` / `.xml` -> `xml` (or `turtle` if file content is Turtle)
    - `.jsonld` -> `json-ld`
    - `.json` -> `json-ld` only if `@context`/`@graph`/`@id` is present;
      otherwise raises `OntologyLoadError` so non-RDF JSON is not misparsed.
    """
    path = Path(file_path)
    if not path.exists():
        raise OntologyLoadError(f"Ontology file not found: {path}")
    if not path.is_file():
        raise OntologyLoadError(f"Ontology path is not a file: {path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_RDF_EXTENSIONS:
        raise OntologyLoadError(
            f"Unsupported ontology file extension '{ext}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_RDF_EXTENSIONS.keys()))}"
        )

    if ext in {".ttl", ".turtle"}:
        return "turtle"

    if ext == ".jsonld":
        return "json-ld"

    if ext == ".json":
        try:
            raw = path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OntologyLoadError(f"Invalid JSON ontology file '{path.name}': {exc}") from exc

        if _is_json_ld(parsed):
            return "json-ld"

        top_keys = list(parsed.keys()) if isinstance(parsed, dict) else [type(parsed).__name__]
        raise OntologyLoadError(
            f"File '{path.name}' is ordinary JSON (not JSON-LD; top-level keys: {top_keys}). "
            "Inspect its Studio JSON schema and add a dedicated parser before loading."
        )

    # .owl / .rdf / .xml: check leading non-whitespace bytes to allow Turtle-in-.owl
    try:
        head = path.read_text(encoding="utf-8", errors="replace").lstrip()[:256]
    except OSError as exc:
        raise OntologyLoadError(f"Unable to read ontology file '{path.name}': {exc}") from exc

    if head.startswith("<"):
        return "xml"
    if head.startswith(("@prefix", "@base", "PREFIX", "BASE")):
        return "turtle"
    return "xml"


def load_ontology(
    file_path: str | Path,
    rdf_format: str | None = None,
) -> LoadedOntology:
    """Load an ontology export file into a read-only RDFLib Graph."""
    path = Path(file_path)
    fmt = rdf_format or detect_ontology_format(path)

    graph = Graph()
    try:
        # Read-only parse; never modifies source export
        graph.parse(location=str(path), format=fmt)
    except Exception as exc:
        raise OntologyLoadError(
            f"Failed to parse ontology '{path.name}' as '{fmt}': {exc}"
        ) from exc

    if len(graph) == 0:
        raise OntologyLoadError(
            f"Ontology file '{path.name}' parsed as '{fmt}' but contains 0 RDF triples."
        )

    return LoadedOntology(
        source_path=path,
        detected_format=fmt,
        graph=graph,
        triple_count=len(graph),
    )
