"""Safe, atomic, versioned filesystem storage for imported ontologies."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from backend.ontology.ontology_config import PROJECT_ROOT

DEFAULT_IMPORTED_ONTOLOGIES_DIR: Path = PROJECT_ROOT / "data" / "ontologies" / "imported"
_SAFE_ID_RE = re.compile(r"[^a-z0-9_-]+")


class OntologyStorageError(Exception):
    """Raised when ontology file storage fails safely."""


def sanitize_ontology_id(raw_id: str) -> str:
    """Derive a filesystem-safe ontology identifier; never trust raw paths."""
    cleaned = _SAFE_ID_RE.sub("-", (raw_id or "").strip().lower()).strip("-_")
    if not cleaned:
        cleaned = "ontology"
    return cleaned[:64]


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target_path.parent), prefix=".tmp_", suffix=".part")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise OntologyStorageError(f"Failed atomic file write: {type(exc).__name__}") from exc


class OntologyFileStorage:
    """Manages immutable versioned ontology directories under `data/ontologies/imported/`."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else DEFAULT_IMPORTED_ONTOLOGIES_DIR

    def _resolve_version_dir(self, ontology_id: str, version: int) -> Path:
        safe_id = sanitize_ontology_id(ontology_id)
        if version < 1:
            raise OntologyStorageError("Version must be >= 1.")
        candidate = (self.base_dir / safe_id / "versions" / f"v{version}").resolve()
        base_resolved = self.base_dir.resolve()
        if base_resolved not in candidate.parents:
            raise OntologyStorageError("Resolved storage path escapes base directory.")
        return candidate

    def store_version(
        self,
        *,
        ontology_id: str,
        version: int,
        original_bytes: bytes,
        original_ext: str,
        normalized_turtle: str,
        metadata: dict[str, Any],
    ) -> dict[str, str]:
        """Atomically persist `original.<ext>`, `normalized.ttl`, and `metadata.json`."""
        ext = original_ext if original_ext.startswith(".") else f".{original_ext}"
        if ext not in {".ttl", ".turtle", ".owl", ".rdf", ".xml", ".jsonld", ".json"}:
            raise OntologyStorageError(f"Unsafe extension: {ext}")

        version_dir = self._resolve_version_dir(ontology_id, version)
        original_path = version_dir / f"original{ext}"
        normalized_path = version_dir / "normalized.ttl"
        metadata_path = version_dir / "metadata.json"

        _atomic_write_bytes(original_path, original_bytes)
        _atomic_write_bytes(normalized_path, normalized_turtle.encode("utf-8"))
        _atomic_write_bytes(
            metadata_path,
            json.dumps(metadata, indent=2, sort_keys=True).encode("utf-8"),
        )

        # Store relative path when inside PROJECT_ROOT to keep registry portable.
        try:
            rel_loc = str(version_dir.relative_to(PROJECT_ROOT.resolve()))
        except ValueError:
            rel_loc = str(version_dir)

        return {
            "storage_location": rel_loc,
            "original_path": str(original_path),
            "normalized_path": str(normalized_path),
            "metadata_path": str(metadata_path),
        }

    def get_original_file_path(self, ontology_id: str, version: int, original_ext: str) -> Path:
        ext = original_ext if original_ext.startswith(".") else f".{original_ext}"
        version_dir = self._resolve_version_dir(ontology_id, version)
        path = version_dir / f"original{ext}"
        if not path.is_file():
            raise OntologyStorageError("Stored original ontology file not found.")
        return path

    def get_normalized_file_path(self, ontology_id: str, version: int) -> Path:
        version_dir = self._resolve_version_dir(ontology_id, version)
        path = version_dir / "normalized.ttl"
        if not path.is_file():
            raise OntologyStorageError("Stored normalized ontology file not found.")
        return path

    def delete_ontology_files(self, ontology_id: str) -> None:
        safe_id = sanitize_ontology_id(ontology_id)
        target = (self.base_dir / safe_id).resolve()
        base_resolved = self.base_dir.resolve()
        if base_resolved not in target.parents:
            raise OntologyStorageError("Unsafe ontology delete path.")
        if target.exists():
            shutil.rmtree(target)
