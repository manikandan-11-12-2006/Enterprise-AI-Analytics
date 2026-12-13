"""Dedicated active ontology validation, compatibility check, and atomic switching service."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.ontology.cube_semantic_mapper import CubeSemanticMapper
from backend.ontology.ontology_config import DEFAULT_ONTOLOGY_PATH
from backend.ontology.ontology_connector import (
    get_shared_ontology_connector,
    set_shared_ontology_source,
)
from backend.ontology.ontology_loader import OntologyLoadError, load_ontology
from backend.ontology.ontology_parser import parse_ontology

from .registry import DEFAULT_ONTOLOGY_ID, OntologyRegistry
from .storage import OntologyFileStorage, OntologyStorageError


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OntologyActivationError(Exception):
    """Raised when ontology activation or compatibility check fails safely."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class OntologyActivationService:
    """Safely validates and atomically switches the active shared RDFLib ontology graph."""

    def __init__(self, registry: OntologyRegistry, storage: OntologyFileStorage) -> None:
        self.registry = registry
        self.storage = storage
        self._activated_at: str | None = None

    def get_active_status(self) -> dict[str, Any]:
        active_rec = self.registry.get_active_ontology()
        conn = get_shared_ontology_connector()
        health = conn.health_check()
        meta = conn.get_ontology_metadata()
        cube_cat = CubeSemanticMapper(conn.graph).build_catalog()
        cube_count = int(cube_cat.get("cube_count") or 0)

        if active_rec is None:
            return {
                "ontology_id": DEFAULT_ONTOLOGY_ID,
                "ontology_name": meta.get("label") or "Automotive Enterprise Intelligence Ontology",
                "version": 1,
                "activated_at": self._activated_at,
                "validation_status": "valid" if health.get("status") == "ok" else "error",
                "triple_count": int(health.get("triple_count") or 0),
                "class_count": int(health.get("class_count") or 0),
                "individual_count": int(health.get("individual_count") or 0),
                "cube_compatible": cube_count > 0,
                "cube_compatibility_notes": f"Default ontology with {cube_count} Cube mapping(s).",
                "is_default": True,
            }

        return {
            "ontology_id": active_rec["ontology_id"],
            "ontology_name": active_rec["ontology_name"],
            "version": int(active_rec["version"]),
            "activated_at": self._activated_at or active_rec["updated_at"],
            "validation_status": active_rec["validation_status"],
            "triple_count": int(active_rec["triple_count"]),
            "class_count": int(active_rec["class_count"]),
            "individual_count": int(active_rec["individual_count"]),
            "cube_compatible": bool(active_rec["cube_compatible"]),
            "cube_compatibility_notes": active_rec["cube_compatibility_notes"],
            "is_default": False,
        }

    def check_activation(self, ontology_id: str, version: int | None = None) -> dict[str, Any]:
        """Validate existence, RDF parsing, non-empty graph, and Cube compatibility without switching."""
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            try:
                loaded = load_ontology(DEFAULT_ONTOLOGY_PATH, rdf_format="turtle")
            except OntologyLoadError as exc:
                raise OntologyActivationError(f"Default ontology failed validation: {exc}", status_code=500) from exc
            parsed = parse_ontology(loaded.graph)
            cube_cat = CubeSemanticMapper(loaded.graph).build_catalog()
            cube_count = int(cube_cat.get("cube_count") or 0)
            return {
                "eligible": True,
                "ontology_id": DEFAULT_ONTOLOGY_ID,
                "ontology_name": "Automotive Enterprise Intelligence Ontology",
                "version": 1,
                "triple_count": loaded.triple_count,
                "class_count": len(parsed.classes),
                "individual_count": len(parsed.individuals),
                "validation_status": "valid",
                "cube_compatible": cube_count > 0,
                "cube_compatibility_notes": f"Default ontology with {cube_count} Cube mapping(s).",
                "target_path": str(DEFAULT_ONTOLOGY_PATH),
            }

        rec = self.registry.get_ontology(ontology_id)
        if not rec:
            raise OntologyActivationError(f"Ontology '{ontology_id}' not found.", status_code=404)

        target_version = version if version is not None else int(rec["version"])
        ver_rec = self.registry.get_version(ontology_id, target_version)
        if not ver_rec:
            raise OntologyActivationError(
                f"Version v{target_version} for ontology '{ontology_id}' not found.",
                status_code=404,
            )

        try:
            norm_path = self.storage.get_normalized_file_path(ontology_id, target_version)
        except OntologyStorageError as exc:
            raise OntologyActivationError(f"Stored ontology file unavailable: {exc}", status_code=422) from exc

        try:
            loaded = load_ontology(norm_path, rdf_format="turtle")
        except OntologyLoadError as exc:
            raise OntologyActivationError(f"Ontology RDF validation failed: {exc}", status_code=422) from exc

        if loaded.triple_count <= 0:
            raise OntologyActivationError("Ontology graph is empty (0 triples).", status_code=422)

        parsed = parse_ontology(loaded.graph)
        cube_cat = CubeSemanticMapper(loaded.graph).build_catalog()
        cube_count = int(cube_cat.get("cube_count") or 0)
        cube_compatible = cube_count > 0
        cube_notes = (
            f"Discovered {cube_count} Cube mapping(s) compatible with EAA semantic mapper."
            if cube_compatible
            else "Valid RDF/OWL ontology with no Cube mappings; ontology_lookup/SPARQL enabled, Cube queries use verified Cube schemas only."
        )

        return {
            "eligible": True,
            "ontology_id": rec["ontology_id"],
            "ontology_name": rec["ontology_name"],
            "version": target_version,
            "triple_count": loaded.triple_count,
            "class_count": len(parsed.classes),
            "individual_count": len(parsed.individuals),
            "validation_status": "valid",
            "cube_compatible": cube_compatible,
            "cube_compatibility_notes": cube_notes,
            "target_path": str(norm_path),
        }

    def activate(self, ontology_id: str, version: int | None = None) -> dict[str, Any]:
        """Validate, atomically swap the shared RDFLib graph, and update registry active state."""
        previous = self.get_active_status()
        check = self.check_activation(ontology_id, version=version)
        target_path = Path(check["target_path"])

        try:
            # Validates and builds new connector BEFORE acquiring _SHARED_CONNECTOR_LOCK to swap.
            set_shared_ontology_source(file_path=target_path, rdf_format="turtle")
        except Exception as exc:
            raise OntologyActivationError(
                f"Failed loading validated ontology into shared connector: {exc}",
                status_code=422,
            ) from exc

        self.registry.set_active_ontology(None if ontology_id == DEFAULT_ONTOLOGY_ID else ontology_id)
        self._activated_at = _utc_iso()

        return {
            "ontology_id": check["ontology_id"],
            "ontology_name": check["ontology_name"],
            "version": check["version"],
            "activated_at": self._activated_at,
            "validation_status": check["validation_status"],
            "triple_count": check["triple_count"],
            "class_count": check["class_count"],
            "individual_count": check["individual_count"],
            "cube_compatible": check["cube_compatible"],
            "cube_compatibility_notes": check["cube_compatibility_notes"],
            "is_active": True,
            "is_default": ontology_id == DEFAULT_ONTOLOGY_ID,
            "previous_ontology": {
                "ontology_id": previous["ontology_id"],
                "ontology_name": previous["ontology_name"],
                "version": previous["version"],
            },
        }

    def deactivate(self) -> dict[str, Any]:
        """Safely roll back to the default automotive enterprise ontology."""
        return self.activate(DEFAULT_ONTOLOGY_ID)

    async def aget_active_status(self) -> dict[str, Any]:
        return await asyncio.to_thread(self.get_active_status)

    async def acheck_activation(self, ontology_id: str, version: int | None = None) -> dict[str, Any]:
        return await asyncio.to_thread(self.check_activation, ontology_id, version)

    async def aactivate(self, ontology_id: str, version: int | None = None) -> dict[str, Any]:
        return await asyncio.to_thread(self.activate, ontology_id, version)

    async def adeactivate(self) -> dict[str, Any]:
        return await asyncio.to_thread(self.deactivate)
