"""Persistent SQLite storage for Google ADK sessions, events, and analytical context."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from google.adk.errors.already_exists_error import AlreadyExistsError
from google.adk.errors.session_not_found_error import SessionNotFoundError
from google.adk.events.event import Event
from google.adk.sessions import _session_util
from google.adk.sessions.base_session_service import (
    BaseSessionService,
    GetSessionConfig,
    ListSessionsResponse,
)
from google.adk.sessions.session import Session

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SESSION_DB_PATH = _PROJECT_ROOT / "data" / "sessions" / "analytics_sessions.db"
DEFAULT_SESSION_TTL_SECONDS = 2_592_000  # 30 days


class SessionPersistenceError(Exception):
    """Raised when SQLite session or analytical-context persistence fails."""


@dataclass(frozen=True)
class SessionPersistenceConfig:
    """Configuration for SQLite session and analytical-context persistence."""

    db_path: Path
    ttl_seconds: int


def load_session_config(
    db_path_override: str | Path | None = None,
    ttl_override: int | None = None,
) -> SessionPersistenceConfig:
    """Load session persistence configuration from environment or overrides."""
    if db_path_override is not None:
        db_path = Path(db_path_override)
    else:
        raw_path = os.getenv("SESSION_DB_PATH", "").strip()
        if raw_path:
            candidate = Path(raw_path)
            db_path = candidate if candidate.is_absolute() else (_PROJECT_ROOT / candidate)
        else:
            db_path = DEFAULT_SESSION_DB_PATH

    if ttl_override is not None:
        ttl_seconds = max(1, int(ttl_override))
    else:
        try:
            ttl_seconds = max(1, int(os.getenv("SESSION_TTL_SECONDS", str(DEFAULT_SESSION_TTL_SECONDS))))
        except ValueError:
            ttl_seconds = DEFAULT_SESSION_TTL_SECONDS

    return SessionPersistenceConfig(db_path=db_path, ttl_seconds=ttl_seconds)


class _SqliteDatabase:
    """Thread-safe SQLite connection factory with WAL mode, FK enforcement, and transactions."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=5.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            return conn
        except sqlite3.Error as exc:
            raise SessionPersistenceError(
                f"Failed to open SQLite session store: {type(exc).__name__}"
            ) from exc

    def run_in_transaction(self, fn: Any) -> Any:
        """Execute `fn(conn)` inside an explicit BEGIN/COMMIT/ROLLBACK transaction."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                result = fn(conn)
                conn.execute("COMMIT;")
                return result
            except (AlreadyExistsError, SessionNotFoundError):
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise
            except SessionPersistenceError:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error as exc:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise SessionPersistenceError(
                    f"SQLite persistence transaction failed: {type(exc).__name__}"
                ) from exc
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        ddl_statements = [
            """
            CREATE TABLE IF NOT EXISTS adk_sessions (
                app_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                state_json TEXT NOT NULL,
                last_update_time REAL NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                PRIMARY KEY (app_name, user_id, session_id)
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_adk_sessions_expires_at
                ON adk_sessions(expires_at);
            """,
            """
            CREATE TABLE IF NOT EXISTS adk_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL,
                app_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                event_json TEXT NOT NULL,
                timestamp REAL NOT NULL,
                FOREIGN KEY (app_name, user_id, session_id)
                    REFERENCES adk_sessions(app_name, user_id, session_id)
                    ON DELETE CASCADE
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_adk_events_session_seq
                ON adk_events(app_name, user_id, session_id, seq);
            """,
            """
            CREATE TABLE IF NOT EXISTS adk_app_state (
                app_name TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS adk_user_state (
                app_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                state_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (app_name, user_id)
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS analytical_contexts (
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                context_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                PRIMARY KEY (user_id, session_id)
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_analytical_contexts_expires_at
                ON analytical_contexts(expires_at);
            """,
        ]

        def _create(conn: sqlite3.Connection) -> None:
            for stmt in ddl_statements:
                conn.execute(stmt)

        self.run_in_transaction(_create)

    def check_health(self) -> dict[str, Any]:
        """Verify SQLite readability and writability without exposing internal file paths."""
        def _ping(conn: sqlite3.Connection) -> None:
            row = conn.execute("SELECT 1 AS ok;").fetchone()
            if not row or row["ok"] != 1:
                raise SessionPersistenceError("SQLite readiness check failed.")
            conn.execute("DELETE FROM adk_sessions WHERE 1 = 0;")

        self.run_in_transaction(_ping)
        return {"status": "ok", "ready": True, "backend": "sqlite"}


def _merge_state(
    app_state: dict[str, Any],
    user_state: dict[str, Any],
    session_state: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(session_state)
    for k, v in app_state.items():
        merged[f"app:{k}"] = v
    for k, v in user_state.items():
        merged[f"user:{k}"] = v
    return merged


class SqliteSessionService(BaseSessionService):
    """Persistent ADK BaseSessionService backed by local SQLite."""

    def __init__(
        self,
        config: SessionPersistenceConfig | None = None,
        db: _SqliteDatabase | None = None,
    ) -> None:
        self.config = config or load_session_config()
        self.db = db or _SqliteDatabase(self.config.db_path)

    def _get_app_and_user_state(
        self,
        conn: sqlite3.Connection,
        app_name: str,
        user_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        app_row = conn.execute(
            "SELECT state_json FROM adk_app_state WHERE app_name = ?;",
            (app_name,),
        ).fetchone()
        user_row = conn.execute(
            "SELECT state_json FROM adk_user_state WHERE app_name = ? AND user_id = ?;",
            (app_name, user_id),
        ).fetchone()
        app_state = json.loads(app_row["state_json"]) if app_row else {}
        user_state = json.loads(user_row["state_json"]) if user_row else {}
        return app_state, user_state

    def _create_session_sync(
        self,
        app_name: str,
        user_id: str,
        state: Optional[dict[str, Any]],
        session_id: Optional[str],
    ) -> Session:
        sid = (session_id or "").strip() or str(uuid.uuid4())
        now = time.time()
        expires_at = now + self.config.ttl_seconds

        state_deltas = _session_util.extract_state_delta(state or {})
        app_delta = state_deltas["app"]
        user_delta = state_deltas["user"]
        session_state = state_deltas["session"]

        def _tx(conn: sqlite3.Connection) -> Session:
            existing = conn.execute(
                """
                SELECT expires_at FROM adk_sessions
                WHERE app_name = ? AND user_id = ? AND session_id = ?;
                """,
                (app_name, user_id, sid),
            ).fetchone()
            if existing is not None:
                if existing["expires_at"] > now:
                    raise AlreadyExistsError(f"Session with id {sid} already exists.")
                conn.execute(
                    """
                    DELETE FROM adk_sessions
                    WHERE app_name = ? AND user_id = ? AND session_id = ?;
                    """,
                    (app_name, user_id, sid),
                )

            app_state, user_state = self._get_app_and_user_state(conn, app_name, user_id)
            if app_delta:
                app_state.update(app_delta)
                conn.execute(
                    """
                    INSERT INTO adk_app_state (app_name, state_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(app_name) DO UPDATE SET
                        state_json = excluded.state_json,
                        updated_at = excluded.updated_at;
                    """,
                    (app_name, json.dumps(app_state), now),
                )
            if user_delta:
                user_state.update(user_delta)
                conn.execute(
                    """
                    INSERT INTO adk_user_state (app_name, user_id, state_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(app_name, user_id) DO UPDATE SET
                        state_json = excluded.state_json,
                        updated_at = excluded.updated_at;
                    """,
                    (app_name, user_id, json.dumps(user_state), now),
                )

            conn.execute(
                """
                INSERT INTO adk_sessions (
                    app_name, user_id, session_id, state_json,
                    last_update_time, created_at, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (app_name, user_id, sid, json.dumps(session_state), now, now, now, expires_at),
            )
            return Session(
                id=sid,
                app_name=app_name,
                user_id=user_id,
                state=_merge_state(app_state, user_state, session_state),
                events=[],
                last_update_time=now,
            )

        return self.db.run_in_transaction(_tx)

    def _get_session_sync(
        self,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Optional[GetSessionConfig],
    ) -> Optional[Session]:
        now = time.time()

        def _tx(conn: sqlite3.Connection) -> Optional[Session]:
            row = conn.execute(
                """
                SELECT state_json, last_update_time, expires_at
                FROM adk_sessions
                WHERE app_name = ? AND user_id = ? AND session_id = ?;
                """,
                (app_name, user_id, session_id),
            ).fetchone()
            if row is None or row["expires_at"] <= now:
                return None

            event_rows = conn.execute(
                """
                SELECT event_json FROM adk_events
                WHERE app_name = ? AND user_id = ? AND session_id = ?
                ORDER BY seq ASC;
                """,
                (app_name, user_id, session_id),
            ).fetchall()

            events = [Event.model_validate_json(r["event_json"]) for r in event_rows]
            if config is not None:
                if config.after_timestamp is not None:
                    events = [e for e in events if e.timestamp >= config.after_timestamp]
                if config.num_recent_events is not None:
                    events = events[-config.num_recent_events :] if config.num_recent_events > 0 else []

            app_state, user_state = self._get_app_and_user_state(conn, app_name, user_id)
            session_state = json.loads(row["state_json"])
            return Session(
                id=session_id,
                app_name=app_name,
                user_id=user_id,
                state=_merge_state(app_state, user_state, session_state),
                events=events,
                last_update_time=row["last_update_time"],
            )

        return self.db.run_in_transaction(_tx)

    def _list_sessions_sync(
        self,
        app_name: str,
        user_id: Optional[str],
    ) -> ListSessionsResponse:
        now = time.time()

        def _tx(conn: sqlite3.Connection) -> ListSessionsResponse:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT user_id, session_id, state_json, last_update_time
                    FROM adk_sessions
                    WHERE app_name = ? AND user_id = ? AND expires_at > ?
                    ORDER BY updated_at DESC;
                    """,
                    (app_name, user_id, now),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT user_id, session_id, state_json, last_update_time
                    FROM adk_sessions
                    WHERE app_name = ? AND expires_at > ?
                    ORDER BY updated_at DESC;
                    """,
                    (app_name, now),
                ).fetchall()

            sessions: list[Session] = []
            for r in rows:
                app_state, user_state = self._get_app_and_user_state(
                    conn, app_name, r["user_id"]
                )
                session_state = json.loads(r["state_json"])
                sessions.append(
                    Session(
                        id=r["session_id"],
                        app_name=app_name,
                        user_id=r["user_id"],
                        state=_merge_state(app_state, user_state, session_state),
                        events=[],
                        last_update_time=r["last_update_time"],
                    )
                )
            return ListSessionsResponse(sessions=sessions)

        return self.db.run_in_transaction(_tx)

    def _delete_session_sync(
        self,
        app_name: str,
        user_id: str,
        session_id: str,
    ) -> None:
        def _tx(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                DELETE FROM adk_sessions
                WHERE app_name = ? AND user_id = ? AND session_id = ?;
                """,
                (app_name, user_id, session_id),
            )

        self.db.run_in_transaction(_tx)

    def _append_event_sync(self, session: Session, event: Event) -> None:
        now = time.time()
        expires_at = now + self.config.ttl_seconds
        event_json = event.model_dump_json()

        def _tx(conn: sqlite3.Connection) -> None:
            row = conn.execute(
                """
                SELECT state_json, expires_at FROM adk_sessions
                WHERE app_name = ? AND user_id = ? AND session_id = ?;
                """,
                (session.app_name, session.user_id, session.id),
            ).fetchone()
            if row is None or row["expires_at"] <= now:
                raise SessionNotFoundError(f"Session {session.id} not found.")

            # Deduplicate re-delivered identical events
            existing_events = conn.execute(
                """
                SELECT event_json FROM adk_events
                WHERE app_name = ? AND user_id = ? AND session_id = ? AND id = ?;
                """,
                (session.app_name, session.user_id, session.id, event.id),
            ).fetchall()
            if any(Event.model_validate_json(r["event_json"]) == event for r in existing_events):
                return

            conn.execute(
                """
                INSERT INTO adk_events (id, app_name, user_id, session_id, event_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    event.id,
                    session.app_name,
                    session.user_id,
                    session.id,
                    event_json,
                    float(event.timestamp),
                ),
            )

            session_state = json.loads(row["state_json"])
            if event.actions and event.actions.state_delta:
                deltas = _session_util.extract_state_delta(event.actions.state_delta)
                app_delta = deltas["app"]
                user_delta = deltas["user"]
                sess_delta = deltas["session"]
                app_state, user_state = self._get_app_and_user_state(
                    conn, session.app_name, session.user_id
                )
                if app_delta:
                    app_state.update(app_delta)
                    conn.execute(
                        """
                        INSERT INTO adk_app_state (app_name, state_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(app_name) DO UPDATE SET
                            state_json = excluded.state_json,
                            updated_at = excluded.updated_at;
                        """,
                        (session.app_name, json.dumps(app_state), now),
                    )
                if user_delta:
                    user_state.update(user_delta)
                    conn.execute(
                        """
                        INSERT INTO adk_user_state (app_name, user_id, state_json, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(app_name, user_id) DO UPDATE SET
                            state_json = excluded.state_json,
                            updated_at = excluded.updated_at;
                        """,
                        (session.app_name, session.user_id, json.dumps(user_state), now),
                    )
                if sess_delta:
                    session_state.update(sess_delta)

            conn.execute(
                """
                UPDATE adk_sessions
                SET state_json = ?, last_update_time = ?, updated_at = ?, expires_at = ?
                WHERE app_name = ? AND user_id = ? AND session_id = ?;
                """,
                (
                    json.dumps(session_state),
                    float(event.timestamp),
                    now,
                    expires_at,
                    session.app_name,
                    session.user_id,
                    session.id,
                ),
            )

        self.db.run_in_transaction(_tx)

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: Optional[dict[str, Any]] = None,
        session_id: Optional[str] = None,
    ) -> Session:
        return await asyncio.to_thread(
            self._create_session_sync, app_name, user_id, state, session_id
        )

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Optional[GetSessionConfig] = None,
    ) -> Optional[Session]:
        return await asyncio.to_thread(
            self._get_session_sync, app_name, user_id, session_id, config
        )

    async def list_sessions(
        self,
        *,
        app_name: str,
        user_id: Optional[str] = None,
    ) -> ListSessionsResponse:
        return await asyncio.to_thread(self._list_sessions_sync, app_name, user_id)

    async def delete_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
    ) -> None:
        await asyncio.to_thread(self._delete_session_sync, app_name, user_id, session_id)

    async def append_event(self, session: Session, event: Event) -> Event:
        if event.partial:
            return event
        await super().append_event(session=session, event=event)
        session.last_update_time = event.timestamp
        await asyncio.to_thread(self._append_event_sync, session, event)
        return event

    def cleanup_expired(self) -> dict[str, int]:
        """Transactionally remove expired ADK sessions (cascading events) and contexts."""
        now = time.time()

        def _tx(conn: sqlite3.Connection) -> dict[str, int]:
            cur_sess = conn.execute(
                "DELETE FROM adk_sessions WHERE expires_at <= ?;", (now,)
            )
            cur_ctx = conn.execute(
                "DELETE FROM analytical_contexts WHERE expires_at <= ?;", (now,)
            )
            return {
                "deleted_sessions": cur_sess.rowcount,
                "deleted_contexts": cur_ctx.rowcount,
            }

        return self.db.run_in_transaction(_tx)

    def health_check(self) -> dict[str, Any]:
        """Return persistence readiness without exposing paths, SQL, or credentials."""
        info = self.db.check_health()
        info["ttl_seconds"] = self.config.ttl_seconds
        return info


class SqliteAnalyticalContextStore:
    """Persistent SQLite store for last-successful per-(user_id, session_id) analytical context."""

    def __init__(
        self,
        config: SessionPersistenceConfig | None = None,
        db: _SqliteDatabase | None = None,
    ) -> None:
        self.config = config or load_session_config()
        self.db = db or _SqliteDatabase(self.config.db_path)

    def get(self, user_id: str, session_id: str) -> Optional[dict[str, Any]]:
        now = time.time()

        def _tx(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
            row = conn.execute(
                """
                SELECT context_json, expires_at FROM analytical_contexts
                WHERE user_id = ? AND session_id = ?;
                """,
                (user_id, session_id),
            ).fetchone()
            if row is None or row["expires_at"] <= now:
                return None
            return dict(json.loads(row["context_json"]))

        return self.db.run_in_transaction(_tx)

    def upsert(
        self,
        user_id: str,
        session_id: str,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        now = time.time()
        expires_at = now + self.config.ttl_seconds
        payload_json = json.dumps(context)

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            conn.execute(
                """
                INSERT INTO analytical_contexts (
                    user_id, session_id, context_json, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, session_id) DO UPDATE SET
                    context_json = excluded.context_json,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at;
                """,
                (user_id, session_id, payload_json, now, expires_at),
            )
            return dict(context)

        return self.db.run_in_transaction(_tx)

    def delete(self, user_id: str, session_id: str) -> None:
        def _tx(conn: sqlite3.Connection) -> None:
            conn.execute(
                "DELETE FROM analytical_contexts WHERE user_id = ? AND session_id = ?;",
                (user_id, session_id),
            )

        self.db.run_in_transaction(_tx)

    def cleanup_expired(self) -> int:
        now = time.time()

        def _tx(conn: sqlite3.Connection) -> int:
            cur = conn.execute(
                "DELETE FROM analytical_contexts WHERE expires_at <= ?;", (now,)
            )
            return cur.rowcount

        return self.db.run_in_transaction(_tx)

    async def aget(self, user_id: str, session_id: str) -> Optional[dict[str, Any]]:
        return await asyncio.to_thread(self.get, user_id, session_id)

    async def aupsert(
        self,
        user_id: str,
        session_id: str,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self.upsert, user_id, session_id, context)

    async def adelete(self, user_id: str, session_id: str) -> None:
        await asyncio.to_thread(self.delete, user_id, session_id)
