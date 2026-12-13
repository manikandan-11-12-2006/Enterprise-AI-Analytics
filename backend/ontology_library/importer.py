"""Shared ontology import pipeline used by both Manual Upload and Studio Sync."""

from __future__ import annotations

import asyncio
from typing import Any

from .parser import validate_and_parse_ontology
from .registry import OntologyRegistry
from .schemas import OntologyImportResponse
from .storage import OntologyFileStorage
from .version_manager import OntologyVersionManager


class OntologyImportService:
    """Unified validation, parsing, versioned storage, and registry service."""

    def __init__(
        self,
        registry: OntologyRegistry,
        storage: OntologyFileStorage | None = None,
    ) -> None:
        self.registry = registry
        self.storage = storage or OntologyFileStorage()
        self.version_manager = OntologyVersionManager(self.registry, self.storage)

    def import_bytes(
        self,
        *,
        raw_bytes: bytes,
        filename: str,
        source_type: str,
        declared_format: str | None = None,
        source_project_id: str | None = None,
        ontology_name: str | None = None,
        description: str | None = None,
        sync_status: str = "manual",
    ) -> OntologyImportResponse:
        parsed = validate_and_parse_ontology(
            raw_bytes=raw_bytes,
            filename=filename,
            declared_format=declared_format,
        )
        status, record = self.version_manager.commit_artifact(
            parsed=parsed,
            source_type=source_type,
            source_project_id=source_project_id,
            ontology_name=ontology_name,
            description=description,
            sync_status=sync_status,
        )
        return OntologyImportResponse(
            status=status,  # type: ignore[arg-type]
            ontology_id=record["ontology_id"],
            ontology_name=record["ontology_name"],
            version=record["version"],
            checksum_sha256=record["checksum_sha256"],
            triple_count=record["triple_count"],
            class_count=record["class_count"],
            individual_count=record["individual_count"],
            object_property_count=record["object_property_count"],
            datatype_property_count=record["datatype_property_count"],
            validation_status=record["validation_status"],
            sync_status=record["sync_status"],
            is_active=bool(record["is_active"]),
            cube_compatible=bool(record["cube_compatible"]),
            cube_compatibility_notes=record["cube_compatibility_notes"],
        )

    async def aimport_bytes(self, **kwargs: Any) -> OntologyImportResponse:
        return await asyncio.to_thread(self.import_bytes, **kwargs)
