"""Immutable version management and SHA-256 deduplication for ontologies."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .parser import ParsedOntologyArtifact
from .registry import OntologyRegistry
from .storage import OntologyFileStorage, sanitize_ontology_id


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OntologyVersionManager:
    """Handles immutable version creation and checksum deduplication."""

    def __init__(self, registry: OntologyRegistry, storage: OntologyFileStorage) -> None:
        self.registry = registry
        self.storage = storage

    def resolve_target_id(
        self,
        *,
        source_type: str,
        source_project_id: str | None,
        ontology_name: str,
        filename: str,
    ) -> str:
        if source_type == "studio_sync" and source_project_id:
            existing = self.registry.get_by_source_project_id(source_project_id)
            if existing:
                return existing["ontology_id"]
            return sanitize_ontology_id(source_project_id)

        stem = Path(filename).stem
        return sanitize_ontology_id(ontology_name or stem or "imported-ontology")

    def commit_artifact(
        self,
        *,
        parsed: ParsedOntologyArtifact,
        source_type: str,
        source_project_id: str | None,
        ontology_name: str | None,
        description: str | None,
        sync_status: str,
    ) -> tuple[str, dict[str, Any]]:
        """Persist a new immutable version or return existing on identical checksum."""
        resolved_name = (
            (ontology_name or "").strip()
            or parsed.label
            or Path(parsed.original_filename).stem
            or "Imported Ontology"
        )
        ontology_id = self.resolve_target_id(
            source_type=source_type,
            source_project_id=source_project_id,
            ontology_name=resolved_name,
            filename=parsed.original_filename,
        )

        existing = self.registry.get_ontology(ontology_id)
        if existing and existing["checksum_sha256"] == parsed.checksum_sha256:
            if source_type == "studio_sync":
                self.registry.touch_sync_status(ontology_id, sync_status)
                existing = self.registry.get_ontology(ontology_id) or existing
            return "duplicate_no_change", existing

        next_version = (existing["version"] + 1) if existing else 1
        now_iso = _utc_iso()
        imported_at = existing["imported_at"] if existing else now_iso

        stored = self.storage.store_version(
            ontology_id=ontology_id,
            version=next_version,
            original_bytes=parsed.original_bytes,
            original_ext=parsed.original_ext,
            normalized_turtle=parsed.normalized_turtle,
            metadata={
                "ontology_id": ontology_id,
                "ontology_name": resolved_name,
                "ontology_iri": parsed.ontology_iri,
                "version": next_version,
                "checksum_sha256": parsed.checksum_sha256,
                "source_type": source_type,
                "source_project_id": source_project_id,
                "detected_format": parsed.detected_format,
                "triple_count": parsed.triple_count,
                "class_count": parsed.class_count,
                "individual_count": parsed.individual_count,
                "object_property_count": parsed.object_property_count,
                "datatype_property_count": parsed.datatype_property_count,
                "cube_compatible": parsed.cube_compatible,
                "created_at": now_iso,
            },
        )

        record: dict[str, Any] = {
            "ontology_id": ontology_id,
            "ontology_name": resolved_name,
            "ontology_iri": parsed.ontology_iri,
            "description": (description or "").strip() or parsed.description or "",
            "source_type": source_type,
            "source_project_id": source_project_id,
            "original_filename": parsed.original_filename,
            "original_format": parsed.detected_format,
            "version": next_version,
            "checksum_sha256": parsed.checksum_sha256,
            "imported_at": imported_at,
            "updated_at": now_iso,
            "triple_count": parsed.triple_count,
            "class_count": parsed.class_count,
            "individual_count": parsed.individual_count,
            "object_property_count": parsed.object_property_count,
            "datatype_property_count": parsed.datatype_property_count,
            "validation_status": "valid",
            "sync_status": sync_status,
            "is_active": existing["is_active"] if existing else False,
            "is_protected": False,
            "cube_compatible": parsed.cube_compatible,
            "cube_compatibility_notes": parsed.cube_compatibility_notes,
            "storage_location": stored["storage_location"],
        }
        self.registry.save_new_version(record)
        return "imported", self.registry.get_ontology(ontology_id) or record
