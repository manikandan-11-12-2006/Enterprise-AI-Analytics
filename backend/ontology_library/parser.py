"""Validated RDF/OWL ontology parser reusing EAA's RDFLib loader and semantic mapper."""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rdflib import URIRef
from rdflib.namespace import OWL, RDF, RDFS

from backend.ontology.cube_semantic_mapper import CubeSemanticMapper
from backend.ontology.ontology_config import SUPPORTED_RDF_EXTENSIONS
from backend.ontology.ontology_loader import OntologyLoadError, load_ontology
from backend.ontology.ontology_parser import extract_namespaces, parse_ontology

DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB

_FORMAT_TO_EXT: dict[str, str] = {
    "turtle": ".ttl",
    "xml": ".owl",
    "rdfxml": ".owl",
    "json-ld": ".jsonld",
    "jsonld": ".jsonld",
}


class OntologyValidationError(Exception):
    """Raised when an uploaded or synced ontology fails validation."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ParsedOntologyArtifact:
    """Validated ontology bytes, normalized Turtle, statistics, and Cube compatibility."""

    original_bytes: bytes
    original_filename: str
    original_ext: str
    detected_format: str
    normalized_turtle: str
    checksum_sha256: str
    ontology_iri: str
    label: str
    description: str
    triple_count: int
    class_count: int
    individual_count: int
    object_property_count: int
    datatype_property_count: int
    cube_compatible: bool
    cube_compatibility_notes: str
    namespaces: dict[str, str]
    classes: list[dict[str, Any]]
    individuals: list[dict[str, Any]]
    object_properties: list[dict[str, Any]]
    datatype_properties: list[dict[str, Any]]
    relationships: list[dict[str, Any]]


def get_max_ontology_upload_bytes() -> int:
    raw = os.getenv("ONTOLOGY_MAX_UPLOAD_BYTES", "").strip()
    if not raw:
        return DEFAULT_MAX_UPLOAD_BYTES
    try:
        return max(1024, int(raw))
    except ValueError:
        return DEFAULT_MAX_UPLOAD_BYTES


def validate_and_parse_ontology(
    raw_bytes: bytes,
    filename: str,
    declared_format: str | None = None,
    max_bytes: int | None = None,
) -> ParsedOntologyArtifact:
    """Validate extension, size, RDF serialization, non-empty graph, and extract metadata."""
    limit = max_bytes if max_bytes is not None else get_max_ontology_upload_bytes()
    if not raw_bytes or not raw_bytes.strip():
        raise OntologyValidationError("Ontology file is empty.", status_code=422)
    if len(raw_bytes) > limit:
        raise OntologyValidationError(
            f"Ontology payload exceeds maximum allowed size of {limit} bytes.",
            status_code=413,
        )

    safe_name = Path(filename or "ontology.ttl").name
    ext = Path(safe_name).suffix.lower()
    if not ext and declared_format:
        ext = _FORMAT_TO_EXT.get(declared_format.strip().lower(), "")
        safe_name = f"{safe_name}{ext}"

    if ext not in SUPPORTED_RDF_EXTENSIONS:
        raise OntologyValidationError(
            f"Unsupported ontology file extension '{ext}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_RDF_EXTENSIONS.keys()))}",
            status_code=422,
        )

    checksum_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    # Parse via a temporary file so detect_ontology_format & RDFLib inspect exact bytes.
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_file = Path(tmpdir) / f"candidate{ext}"
        tmp_file.write_bytes(raw_bytes)
        try:
            loaded = load_ontology(tmp_file)
        except OntologyLoadError as exc:
            raise OntologyValidationError(str(exc), status_code=422) from exc

    if loaded.triple_count <= 0:
        raise OntologyValidationError("Parsed RDF graph contains zero triples.", status_code=422)

    g = loaded.graph
    summary = parse_ontology(g)
    namespaces = extract_namespaces(g)

    ontology_iris = [str(s) for s in g.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)]
    primary_iri = ontology_iris[0] if ontology_iris else ""
    label = ""
    description = ""
    if primary_iri:
        subj = URIRef(primary_iri)
        labels = [str(o) for o in g.objects(subj, RDFS.label)]
        comments = [str(o) for o in g.objects(subj, RDFS.comment)]
        label = labels[0] if labels else ""
        description = comments[0] if comments else ""

    # Check Cube semantic mapping compatibility without failing syntactic RDF import.
    catalog = CubeSemanticMapper(g).build_catalog()
    cube_count = int(catalog.get("cube_count") or 0)
    if cube_count > 0:
        cube_compatible = True
        cube_notes = f"Discovered {cube_count} Cube mapping(s) compatible with EAA semantic mapper."
    else:
        cube_compatible = False
        cube_notes = (
            "Valid RDF/OWL ontology, but no Cube annotations (cubeName/measure/dimension) "
            "were found; queryable via ontology lookup/SPARQL only."
        )

    normalized_turtle = g.serialize(format="turtle")

    return ParsedOntologyArtifact(
        original_bytes=raw_bytes,
        original_filename=safe_name,
        original_ext=ext,
        detected_format=loaded.detected_format,
        normalized_turtle=normalized_turtle,
        checksum_sha256=checksum_sha256,
        ontology_iri=primary_iri,
        label=label,
        description=description,
        triple_count=loaded.triple_count,
        class_count=len(summary.classes),
        individual_count=len(summary.individuals),
        object_property_count=len(summary.object_properties),
        datatype_property_count=len(summary.data_properties),
        cube_compatible=cube_compatible,
        cube_compatibility_notes=cube_notes,
        namespaces=namespaces,
        classes=summary.classes,
        individuals=summary.individuals,
        object_properties=summary.object_properties,
        datatype_properties=summary.data_properties,
        relationships=summary.relationships,
    )
