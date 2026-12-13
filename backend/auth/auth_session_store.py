"""SQLite-backed authentication sessions and single-use OIDC PKCE/state storage."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from backend.api.session_store import _SqliteDatabase


class AuthSessionError(Exception):
    """Raised when SQLite auth session persistence fails."""


class SqliteAuthSessionStore:
    """Persists OIDC PKCE/state/nonce challenges and server-side auth sessions in SQLite."""

    def __init__(self, db: "_SqliteDatabase | None" = None, db_path: str | Path | None = None) -> None:
        if db is not None:
            self.db = db
        else:
            from backend.api.session_store import _SqliteDatabase, load_session_config

            cfg = load_session_config(db_path_override=db_path)
            self.db = _SqliteDatabase(cfg.db_path)
        self._init_auth_schema()

    def _init_auth_schema(self) -> None:
        ddl_statements = [
            """
            CREATE TABLE IF NOT EXISTS oidc_auth_states (
                state TEXT PRIMARY KEY,
                nonce TEXT NOT NULL,
                code_verifier TEXT NOT NULL,
                redirect_after TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                consumed_at REAL
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_oidc_auth_states_expires_at
                ON oidc_auth_states(expires_at);
            """,
            """
            CREATE TABLE IF NOT EXISTS auth_sessions (
                auth_session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                display_name TEXT NOT NULL,
                email TEXT NOT NULL,
                role TEXT NOT NULL,
                plant_ids_json TEXT NOT NULL,
                csrf_token TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked_at REAL
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at
                ON auth_sessions(expires_at);
            """,
        ]

        def _create(conn: Any) -> None:
            for stmt in ddl_statements:
                conn.execute(stmt)

        self.db.run_in_transaction(_create)

    def create_auth_state(
        self,
        state: str,
        nonce: str,
        code_verifier: str,
        redirect_after: str = "/",
        ttl_seconds: int = 300,
    ) -> None:
        now = time.time()
        expires_at = now + max(30, ttl_seconds)

        def _tx(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO oidc_auth_states (
                    state, nonce, code_verifier, redirect_after, created_at, expires_at, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL);
                """,
                (state, nonce, code_verifier, redirect_after or "/", now, expires_at),
            )

        self.db.run_in_transaction(_tx)

    def consume_auth_state(self, state: str) -> dict[str, Any] | None:
        """Atomically consume a single-use OIDC state record; return None if missing, expired, or reused."""
        if not state:
            return None
        now = time.time()

        def _tx(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT state, nonce, code_verifier, redirect_after, expires_at, consumed_at
                FROM oidc_auth_states
                WHERE state = ?;
                """,
                (state,),
            ).fetchone()
            if row is None:
                return None
            if row["consumed_at"] is not None or float(row["expires_at"]) <= now:
                return None
            conn.execute(
                "UPDATE oidc_auth_states SET consumed_at = ? WHERE state = ?;",
                (now, state),
            )
            return {
                "state": row["state"],
                "nonce": row["nonce"],
                "code_verifier": row["code_verifier"],
                "redirect_after": row["redirect_after"],
            }

        return self.db.run_in_transaction(_tx)

    def create_auth_session(
        self,
        user_id: str,
        display_name: str,
        email: str,
        role: str,
        plant_ids: list[str],
        ttl_seconds: int = 28800,
    ) -> dict[str, Any]:
        """Create a fresh server-side auth session with rotated session ID and CSRF token."""
        now = time.time()
        expires_at = now + max(60, ttl_seconds)
        auth_session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        plant_list = [str(p) for p in plant_ids]

        def _tx(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO auth_sessions (
                    auth_session_id, user_id, display_name, email, role,
                    plant_ids_json, csrf_token, created_at, updated_at, expires_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL);
                """,
                (
                    auth_session_id,
                    user_id,
                    display_name,
                    email,
                    role,
                    json.dumps(plant_list),
                    csrf_token,
                    now,
                    now,
                    expires_at,
                ),
            )

        self.db.run_in_transaction(_tx)
        return {
            "auth_session_id": auth_session_id,
            "user_id": user_id,
            "display_name": display_name,
            "email": email,
            "role": role,
            "plant_ids": plant_list,
            "csrf_token": csrf_token,
            "expires_at": expires_at,
        }

    def get_auth_session(self, auth_session_id: str | None) -> dict[str, Any] | None:
        if not auth_session_id:
            return None
        now = time.time()

        def _tx(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT auth_session_id, user_id, display_name, email, role,
                       plant_ids_json, csrf_token, expires_at, revoked_at
                FROM auth_sessions
                WHERE auth_session_id = ?;
                """,
                (auth_session_id,),
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None or float(row["expires_at"]) <= now:
                return None
            return {
                "auth_session_id": row["auth_session_id"],
                "user_id": row["user_id"],
                "display_name": row["display_name"],
                "email": row["email"],
                "role": row["role"],
                "plant_ids": list(json.loads(row["plant_ids_json"] or "[]")),
                "csrf_token": row["csrf_token"],
                "expires_at": float(row["expires_at"]),
            }

        return self.db.run_in_transaction(_tx)

    def revoke_auth_session(self, auth_session_id: str | None) -> bool:
        if not auth_session_id:
            return False
        now = time.time()

        def _tx(conn: Any) -> bool:
            cur = conn.execute(
                """
                UPDATE auth_sessions
                SET revoked_at = ?, updated_at = ?
                WHERE auth_session_id = ? AND revoked_at IS NULL;
                """,
                (now, now, auth_session_id),
            )
            return cur.rowcount > 0

        return bool(self.db.run_in_transaction(_tx))

    @staticmethod
    def verify_csrf(session: dict[str, Any] | None, provided_csrf: str | None) -> bool:
        if not session or not provided_csrf:
            return False
        expected = str(session.get("csrf_token") or "")
        if not expected:
            return False
        return hmac.compare_digest(expected, str(provided_csrf))

    def cleanup_expired(self) -> dict[str, int]:
        now = time.time()

        def _tx(conn: Any) -> dict[str, int]:
            c1 = conn.execute(
                "DELETE FROM oidc_auth_states WHERE expires_at <= ? OR consumed_at IS NOT NULL;",
                (now,),
            )
            c2 = conn.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= ? OR revoked_at IS NOT NULL;",
                (now,),
            )
            return {
                "deleted_auth_states": int(c1.rowcount or 0),
                "deleted_auth_sessions": int(c2.rowcount or 0),
            }

        return self.db.run_in_transaction(_tx)

    async def acreate_auth_state(self, *args: Any, **kwargs: Any) -> None:
        await asyncio.to_thread(self.create_auth_state, *args, **kwargs)

    async def aconsume_auth_state(self, state: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.consume_auth_state, state)

    async def acreate_auth_session(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.create_auth_session, *args, **kwargs)

    async def aget_auth_session(self, auth_session_id: str | None) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_auth_session, auth_session_id)

    async def arevoke_auth_session(self, auth_session_id: str | None) -> bool:
        return await asyncio.to_thread(self.revoke_auth_session, auth_session_id)

    async def acleanup_expired(self) -> dict[str, int]:
        return await asyncio.to_thread(self.cleanup_expired)
