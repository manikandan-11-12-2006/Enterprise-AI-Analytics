"""SQLite-backed Ontology Registry, version history, and Studio sync replay/idempotency store."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from backend.api.session_store import _SqliteDatabase

DEFAULT_ONTOLOGY_ID = "default-automotive"


class OntologyRegistryError(Exception):
    """Raised when an ontology registry operation fails."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


def _utc_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc).isoformat()


class OntologyRegistry:
    """Persists imported ontology metadata, immutable versions, and sync replay/idempotency state."""

    def __init__(self, db: "_SqliteDatabase | None" = None, db_path: str | Path | None = None) -> None:
        if db is not None:
            self.db = db
        else:
            from backend.api.session_store import _SqliteDatabase, load_session_config

            cfg = load_session_config(db_path_override=db_path)
            self.db = _SqliteDatabase(cfg.db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        ddl = [
            """
            CREATE TABLE IF NOT EXISTS ontology_registry (
                ontology_id TEXT PRIMARY KEY,
                ontology_name TEXT NOT NULL,
                ontology_iri TEXT NOT NULL,
                description TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_project_id TEXT,
                original_filename TEXT NOT NULL,
                original_format TEXT NOT NULL,
                version INTEGER NOT NULL,
                checksum_sha256 TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                triple_count INTEGER NOT NULL,
                class_count INTEGER NOT NULL,
                individual_count INTEGER NOT NULL,
                object_property_count INTEGER NOT NULL,
                datatype_property_count INTEGER NOT NULL,
                validation_status TEXT NOT NULL,
                sync_status TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 0,
                is_protected INTEGER NOT NULL DEFAULT 0,
                cube_compatible INTEGER NOT NULL DEFAULT 0,
                cube_compatibility_notes TEXT NOT NULL DEFAULT '',
                storage_location TEXT NOT NULL DEFAULT ''
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS ontology_versions (
                ontology_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                checksum_sha256 TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                original_format TEXT NOT NULL,
                triple_count INTEGER NOT NULL,
                class_count INTEGER NOT NULL,
                individual_count INTEGER NOT NULL,
                object_property_count INTEGER NOT NULL,
                datatype_property_count INTEGER NOT NULL,
                validation_status TEXT NOT NULL,
                cube_compatible INTEGER NOT NULL DEFAULT 0,
                cube_compatibility_notes TEXT NOT NULL DEFAULT '',
                storage_location TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (ontology_id, version),
                FOREIGN KEY (ontology_id)
                    REFERENCES ontology_registry(ontology_id)
                    ON DELETE CASCADE
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS ontology_sync_nonces (
                nonce TEXT PRIMARY KEY,
                expires_at REAL NOT NULL
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS ontology_sync_events (
                idempotency_key TEXT PRIMARY KEY,
                payload_sha256 TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            );
            """,
        ]

        def _create(conn: Any) -> None:
            for stmt in ddl:
                conn.execute(stmt)

        self.db.run_in_transaction(_create)

    @staticmethod
    def _row_to_record(row: Any) -> dict[str, Any]:
        return {
            "ontology_id": row["ontology_id"],
            "ontology_name": row["ontology_name"],
            "ontology_iri": row["ontology_iri"],
            "description": row["description"],
            "source_type": row["source_type"],
            "source_project_id": row["source_project_id"],
            "original_filename": row["original_filename"],
            "original_format": row["original_format"],
            "version": int(row["version"]),
            "checksum_sha256": row["checksum_sha256"],
            "imported_at": row["imported_at"],
            "updated_at": row["updated_at"],
            "triple_count": int(row["triple_count"]),
            "class_count": int(row["class_count"]),
            "individual_count": int(row["individual_count"]),
            "object_property_count": int(row["object_property_count"]),
            "datatype_property_count": int(row["datatype_property_count"]),
            "validation_status": row["validation_status"],
            "sync_status": row["sync_status"],
            "is_active": bool(row["is_active"]),
            "is_protected": bool(row["is_protected"]),
            "cube_compatible": bool(row["cube_compatible"]),
            "cube_compatibility_notes": row["cube_compatibility_notes"],
            "storage_location": row["storage_location"],
        }

    def get_ontology(self, ontology_id: str) -> dict[str, Any] | None:
        def _tx(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM ontology_registry WHERE ontology_id = ?;",
                (ontology_id,),
            ).fetchone()
            return self._row_to_record(row) if row else None

        return self.db.run_in_transaction(_tx)

    def get_by_source_project_id(self, source_project_id: str) -> dict[str, Any] | None:
        def _tx(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM ontology_registry WHERE source_project_id = ? ORDER BY updated_at DESC LIMIT 1;",
                (source_project_id,),
            ).fetchone()
            return self._row_to_record(row) if row else None

        return self.db.run_in_transaction(_tx)

    def list_ontologies(self) -> list[dict[str, Any]]:
        def _tx(conn: Any) -> list[dict[str, Any]]:
            rows = conn.execute(
                "SELECT * FROM ontology_registry ORDER BY updated_at DESC;"
            ).fetchall()
            return [self._row_to_record(r) for r in rows]

        return self.db.run_in_transaction(_tx)

    def list_versions(self, ontology_id: str) -> list[dict[str, Any]]:
        def _tx(conn: Any) -> list[dict[str, Any]]:
            rows = conn.execute(
                "SELECT * FROM ontology_versions WHERE ontology_id = ? ORDER BY version DESC;",
                (ontology_id,),
            ).fetchall()
            return [
                {
                    "ontology_id": r["ontology_id"],
                    "version": int(r["version"]),
                    "checksum_sha256": r["checksum_sha256"],
                    "original_filename": r["original_filename"],
                    "original_format": r["original_format"],
                    "triple_count": int(r["triple_count"]),
                    "class_count": int(r["class_count"]),
                    "individual_count": int(r["individual_count"]),
                    "object_property_count": int(r["object_property_count"]),
                    "datatype_property_count": int(r["datatype_property_count"]),
                    "validation_status": r["validation_status"],
                    "cube_compatible": bool(r["cube_compatible"]),
                    "cube_compatibility_notes": r["cube_compatibility_notes"],
                    "storage_location": r["storage_location"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

        return self.db.run_in_transaction(_tx)

    def get_version(self, ontology_id: str, version: int) -> dict[str, Any] | None:
        def _tx(conn: Any) -> dict[str, Any] | None:
            r = conn.execute(
                "SELECT * FROM ontology_versions WHERE ontology_id = ? AND version = ?;",
                (ontology_id, version),
            ).fetchone()
            if not r:
                return None
            return {
                "ontology_id": r["ontology_id"],
                "version": int(r["version"]),
                "checksum_sha256": r["checksum_sha256"],
                "original_filename": r["original_filename"],
                "original_format": r["original_format"],
                "triple_count": int(r["triple_count"]),
                "class_count": int(r["class_count"]),
                "individual_count": int(r["individual_count"]),
                "object_property_count": int(r["object_property_count"]),
                "datatype_property_count": int(r["datatype_property_count"]),
                "validation_status": r["validation_status"],
                "cube_compatible": bool(r["cube_compatible"]),
                "cube_compatibility_notes": r["cube_compatibility_notes"],
                "storage_location": r["storage_location"],
                "created_at": r["created_at"],
            }

        return self.db.run_in_transaction(_tx)

    def save_new_version(self, record: dict[str, Any]) -> None:
        """Upsert ontology_registry (always preserving is_active=0 for new imports) and insert version."""
        def _tx(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO ontology_registry (
                    ontology_id, ontology_name, ontology_iri, description,
                    source_type, source_project_id, original_filename, original_format,
                    version, checksum_sha256, imported_at, updated_at,
                    triple_count, class_count, individual_count,
                    object_property_count, datatype_property_count,
                    validation_status, sync_status, is_active, is_protected,
                    cube_compatible, cube_compatibility_notes, storage_location
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ontology_id) DO UPDATE SET
                    ontology_name = excluded.ontology_name,
                    ontology_iri = excluded.ontology_iri,
                    description = excluded.description,
                    source_type = excluded.source_type,
                    source_project_id = excluded.source_project_id,
                    original_filename = excluded.original_filename,
                    original_format = excluded.original_format,
                    version = excluded.version,
                    checksum_sha256 = excluded.checksum_sha256,
                    updated_at = excluded.updated_at,
                    triple_count = excluded.triple_count,
                    class_count = excluded.class_count,
                    individual_count = excluded.individual_count,
                    object_property_count = excluded.object_property_count,
                    datatype_property_count = excluded.datatype_property_count,
                    validation_status = excluded.validation_status,
                    sync_status = excluded.sync_status,
                    cube_compatible = excluded.cube_compatible,
                    cube_compatibility_notes = excluded.cube_compatibility_notes,
                    storage_location = excluded.storage_location;
                """,
                (
                    record["ontology_id"],
                    record["ontology_name"],
                    record["ontology_iri"],
                    record["description"],
                    record["source_type"],
                    record["source_project_id"],
                    record["original_filename"],
                    record["original_format"],
                    int(record["version"]),
                    record["checksum_sha256"],
                    record["imported_at"],
                    record["updated_at"],
                    int(record["triple_count"]),
                    int(record["class_count"]),
                    int(record["individual_count"]),
                    int(record["object_property_count"]),
                    int(record["datatype_property_count"]),
                    record["validation_status"],
                    record["sync_status"],
                    0,  # Never auto-activate on import/sync
                    0,
                    1 if record["cube_compatible"] else 0,
                    record["cube_compatibility_notes"],
                    record["storage_location"],
                ),
            )
            conn.execute(
                """
                INSERT INTO ontology_versions (
                    ontology_id, version, checksum_sha256, original_filename, original_format,
                    triple_count, class_count, individual_count,
                    object_property_count, datatype_property_count,
                    validation_status, cube_compatible, cube_compatibility_notes,
                    storage_location, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    record["ontology_id"],
                    int(record["version"]),
                    record["checksum_sha256"],
                    record["original_filename"],
                    record["original_format"],
                    int(record["triple_count"]),
                    int(record["class_count"]),
                    int(record["individual_count"]),
                    int(record["object_property_count"]),
                    int(record["datatype_property_count"]),
                    record["validation_status"],
                    1 if record["cube_compatible"] else 0,
                    record["cube_compatibility_notes"],
                    record["storage_location"],
                    record["updated_at"],
                ),
            )

        self.db.run_in_transaction(_tx)

    def touch_sync_status(self, ontology_id: str, sync_status: str) -> None:
        now_iso = _utc_iso()

        def _tx(conn: Any) -> None:
            conn.execute(
                "UPDATE ontology_registry SET sync_status = ?, updated_at = ? WHERE ontology_id = ?;",
                (sync_status, now_iso, ontology_id),
            )

        self.db.run_in_transaction(_tx)

    def set_active_ontology(self, ontology_id: str | None) -> None:
        """Mark one imported ontology active, or deactivate all (returning to default)."""
        def _tx(conn: Any) -> None:
            conn.execute("UPDATE ontology_registry SET is_active = 0;")
            if ontology_id and ontology_id != DEFAULT_ONTOLOGY_ID:
                cur = conn.execute(
                    "UPDATE ontology_registry SET is_active = 1 WHERE ontology_id = ?;",
                    (ontology_id,),
                )
                if cur.rowcount == 0:
                    raise OntologyRegistryError("Ontology not found.", status_code=404)

        self.db.run_in_transaction(_tx)

    def get_active_ontology(self) -> dict[str, Any] | None:
        def _tx(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                "SELECT * FROM ontology_registry WHERE is_active = 1 LIMIT 1;"
            ).fetchone()
            return self._row_to_record(row) if row else None

        return self.db.run_in_transaction(_tx)

    def delete_ontology(self, ontology_id: str) -> dict[str, Any]:
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            raise OntologyRegistryError("Default automotive ontology is protected and cannot be deleted.", status_code=409)

        def _tx(conn: Any) -> dict[str, Any]:
            row = conn.execute(
                "SELECT * FROM ontology_registry WHERE ontology_id = ?;",
                (ontology_id,),
            ).fetchone()
            if not row:
                raise OntologyRegistryError("Ontology not found.", status_code=404)
            rec = self._row_to_record(row)
            if rec["is_protected"]:
                raise OntologyRegistryError("Protected ontology cannot be deleted.", status_code=409)
            if rec["is_active"]:
                raise OntologyRegistryError(
                    "Cannot delete the currently active ontology. Deactivate it first.",
                    status_code=409,
                )
            conn.execute("DELETE FROM ontology_registry WHERE ontology_id = ?;", (ontology_id,))
            return rec

        return self.db.run_in_transaction(_tx)

    def consume_sync_nonce(self, nonce: str, ttl_seconds: int = 300) -> bool:
        """Persist single-use sync nonce; return False if replayed within TTL."""
        now = time.time()
        expires_at = now + max(60, ttl_seconds)

        def _tx(conn: Any) -> bool:
            conn.execute("DELETE FROM ontology_sync_nonces WHERE expires_at <= ?;", (now,))
            existing = conn.execute(
                "SELECT nonce FROM ontology_sync_nonces WHERE nonce = ?;",
                (nonce,),
            ).fetchone()
            if existing is not None:
                return False
            conn.execute(
                "INSERT INTO ontology_sync_nonces (nonce, expires_at) VALUES (?, ?);",
                (nonce, expires_at),
            )
            return True

        return bool(self.db.run_in_transaction(_tx))

    def get_idempotent_sync_event(self, idempotency_key: str) -> dict[str, Any] | None:
        now = time.time()

        def _tx(conn: Any) -> dict[str, Any] | None:
            conn.execute("DELETE FROM ontology_sync_events WHERE expires_at <= ?;", (now,))
            row = conn.execute(
                "SELECT payload_sha256, response_json FROM ontology_sync_events WHERE idempotency_key = ?;",
                (idempotency_key,),
            ).fetchone()
            if not row:
                return None
            return {
                "payload_sha256": row["payload_sha256"],
                "response": json.loads(row["response_json"]),
            }

        return self.db.run_in_transaction(_tx)

    def save_idempotent_sync_event(
        self,
        idempotency_key: str,
        payload_sha256: str,
        response: dict[str, Any],
        ttl_seconds: int = 86400,
    ) -> None:
        now = time.time()
        expires_at = now + max(60, ttl_seconds)

        def _tx(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO ontology_sync_events (
                    idempotency_key, payload_sha256, response_json, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                    payload_sha256 = excluded.payload_sha256,
                    response_json = excluded.response_json,
                    expires_at = excluded.expires_at;
                """,
                (idempotency_key, payload_sha256, json.dumps(response), now, expires_at),
            )

        self.db.run_in_transaction(_tx)

    async def aget_ontology(self, ontology_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_ontology, ontology_id)

    async def alist_ontologies(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.list_ontologies)

    async def alist_versions(self, ontology_id: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.list_versions, ontology_id)

    async def aget_version(self, ontology_id: str, version: int) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_version, ontology_id, version)

    async def aset_active_ontology(self, ontology_id: str | None) -> None:
        await asyncio.to_thread(self.set_active_ontology, ontology_id)

    async def aget_active_ontology(self) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_active_ontology)

    async def adelete_ontology(self, ontology_id: str) -> dict[str, Any]:
        return await asyncio.to_thread(self.delete_ontology, ontology_id)
