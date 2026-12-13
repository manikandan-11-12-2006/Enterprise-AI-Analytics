"""Ontology and Cube-mapping validation (fail-closed)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from .ontology_config import CUBE_ANNOTATION_KEYS


def _local_name(uri: URIRef | str) -> str:
    text = str(uri)
    if "#" in text:
        return text.rsplit("#", 1)[-1]
    return text.rstrip("/").rsplit("/", 1)[-1]


def _parse_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    return None


def _normalize_multi_value(values: list[str]) -> list[str]:
    """Support both repeated RDF triples and comma-separated composite keys."""
    result: list[str] = []
    for val in values:
        for part in val.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in result:
                result.append(cleaned)
    return result


@dataclass(frozen=True)
class CubeMappingValidationResult:
    """Validation report for Cube annotations discovered on an ontology entity."""

    subject_uri: str
    subject_name: str
    annotations: dict[str, Any]
    is_queryable: bool
    is_valid: bool
    has_security_context: bool
    missing_fields: list[str]
    warnings: list[str]


def extract_cube_annotations_for_subject(graph: Graph, subject: URIRef) -> dict[str, Any]:
    """Discover Cube-related annotation values on a subject without assuming schema."""
    key_lookup = {k.lower(): k for k in CUBE_ANNOTATION_KEYS}
    raw_values: dict[str, list[str]] = {}

    for pred, obj in graph.predicate_objects(subject):
        if not isinstance(pred, URIRef):
            continue
        local = _local_name(pred).lower()
        if local in key_lookup:
            canonical = key_lookup[local]
            raw_values.setdefault(canonical, []).append(str(obj))

    normalized: dict[str, Any] = {}
    multi_keys = {"joinKey", "supportedGranularities", "segment"}
    for key, vals in raw_values.items():
        if key in multi_keys or len(vals) > 1:
            normalized[key] = _normalize_multi_value(vals)
        else:
            normalized[key] = vals[0]
    return normalized


def validate_cube_mapping(
    subject_uri: str,
    annotations: dict[str, Any],
    require_security_context: bool = True,
) -> CubeMappingValidationResult:
    """Validate Cube mapping completeness using fail-closed semantics.

    Note: Ontology metadata describes structural/security-context mappings only
    and NEVER enforces access control itself.
    """
    missing: list[str] = []
    warnings: list[str] = []

    raw_queryable = annotations.get("isQueryable")
    if isinstance(raw_queryable, list):
        raw_queryable = raw_queryable[0] if raw_queryable else None
    parsed_queryable = _parse_bool(str(raw_queryable) if raw_queryable is not None else None)

    if parsed_queryable is None:
        missing.append("isQueryable")
        is_queryable = False
    else:
        is_queryable = parsed_queryable
        if not is_queryable:
            warnings.append("Concept is explicitly marked isQueryable=false.")

    has_cube_or_view = bool(annotations.get("cubeName") or annotations.get("viewName"))
    if not has_cube_or_view:
        missing.append("cubeName|viewName")

    has_member = bool(
        annotations.get("measure")
        or annotations.get("dimension")
        or annotations.get("segment")
    )
    if not has_member:
        missing.append("measure|dimension|segment")

    if annotations.get("joinTargetCube"):
        if not annotations.get("joinKey"):
            missing.append("joinKey")
        if not annotations.get("joinRelationship"):
            missing.append("joinRelationship")

    has_security_context = bool(annotations.get("securityContextKey"))
    if require_security_context and not has_security_context:
        missing.append("securityContextKey")

    # Fail closed: valid only if queryable AND no required metadata is missing
    is_valid = is_queryable and len(missing) == 0

    return CubeMappingValidationResult(
        subject_uri=subject_uri,
        subject_name=_local_name(subject_uri),
        annotations=annotations,
        is_queryable=is_queryable,
        is_valid=is_valid,
        has_security_context=has_security_context,
        missing_fields=missing,
        warnings=warnings,
    )


def validate_ontology_graph(
    graph: Graph,
    require_security_context: bool = True,
) -> dict[str, Any]:
    """Validate basic RDF structure and all discovered Cube mappings in a graph."""
    triple_count = len(graph)
    has_classes = any(
        True for t in (OWL.Class, RDFS.Class) for _ in graph.subjects(RDF.type, t)
    )

    candidate_subjects: set[URIRef] = set()
    key_lookup = {k.lower() for k in CUBE_ANNOTATION_KEYS}
    for subj, pred, _ in graph:
        if isinstance(subj, URIRef) and isinstance(pred, URIRef):
            if _local_name(pred).lower() in key_lookup:
                candidate_subjects.add(subj)

    mappings: list[CubeMappingValidationResult] = []
    for subj in sorted(candidate_subjects, key=str):
        ann = extract_cube_annotations_for_subject(graph, subj)
        mappings.append(
            validate_cube_mapping(
                subject_uri=str(subj),
                annotations=ann,
                require_security_context=require_security_context,
            )
        )

    valid_count = sum(1 for m in mappings if m.is_valid)
    invalid_count = len(mappings) - valid_count

    return {
        "triple_count": triple_count,
        "has_classes": has_classes,
        "cube_annotated_concepts": len(mappings),
        "valid_cube_mappings": valid_count,
        "incomplete_or_non_queryable": invalid_count,
        "mappings": mappings,
    }
