"""Phase 14.2 tests for persistent SQLite ADK sessions and analytical context."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from google.adk.errors.already_exists_error import AlreadyExistsError
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.adk.sessions.base_session_service import GetSessionConfig
from google.genai import types

from backend.api import (
    SessionPersistenceConfig,
    SessionPersistenceError,
    SqliteAnalyticalContextStore,
    SqliteSessionService,
    create_app,
)
from backend.cube import CubeClient, CubeConfig
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.tools import query_cube, result_formatter, set_cube_client
from tests.test_phase13_conversational_analytics import FULL_8_META


def _fake_event(tool_name=None, tool_args=None, tool_resp=None, text=None):
    parts = []
    if tool_name is not None:
        parts.append(
            SimpleNamespace(
                function_call=SimpleNamespace(name=tool_name, args=tool_args or {}),
                function_response=SimpleNamespace(name=tool_name, response=tool_resp or {}),
                text=None,
            )
        )
    if text is not None:
        parts.append(SimpleNamespace(function_call=None, function_response=None, text=text))
    return SimpleNamespace(
        author=root_agent.name,
        content=SimpleNamespace(parts=parts),
        is_final_response=lambda: text is not None,
    )


class TestPhase142Persistence(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_sessions.db"

    def tearDown(self) -> None:
        set_cube_client(None)
        self._tmp.cleanup()

    def test_01_sqlite_init_pragmas_and_foreign_keys(self) -> None:
        cfg = SessionPersistenceConfig(db_path=self.db_path, ttl_seconds=3600)
        svc = SqliteSessionService(config=cfg)
        self.assertTrue(self.db_path.exists())
        health = svc.health_check()
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["ready"])
        self.assertEqual(health["backend"], "sqlite")
        self.assertEqual(health["ttl_seconds"], 3600)

        conn = sqlite3.connect(str(self.db_path))
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            self.assertTrue(
                {"adk_sessions", "adk_events", "analytical_contexts"}.issubset(tables)
            )
        finally:
            conn.close()

        # Foreign key enforcement: inserting orphan event must fail
        def _orphan(c: sqlite3.Connection) -> None:
            c.execute(
                "INSERT INTO adk_events (id, app_name, user_id, session_id, event_json, timestamp) "
                "VALUES ('e1', 'app', 'u1', 'missing', '{}', 1.0);"
            )

        with self.assertRaises(SessionPersistenceError):
            svc.db.run_in_transaction(_orphan)

    def test_02_adk_session_and_event_roundtrip_and_ordering(self) -> None:
        async def run() -> None:
            cfg = SessionPersistenceConfig(db_path=self.db_path, ttl_seconds=3600)
            svc1 = SqliteSessionService(config=cfg)
            sess = await svc1.create_session(
                app_name="app1",
                user_id="alice",
                state={"topic": "production", "app:global_flag": True, "user:pref": "bar"},
                session_id="s-rt",
            )
            with self.assertRaises(AlreadyExistsError):
                await svc1.create_session(app_name="app1", user_id="alice", session_id="s-rt")

            ev1 = Event(
                id="ev-1",
                author="user",
                timestamp=100.0,
                content=types.Content(role="user", parts=[types.Part.from_text(text="Hi")]),
            )
            ev2 = Event(
                id="ev-2",
                author="enterprise_analytics_agent",
                timestamp=200.0,
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(name="query_cube", args={"measures": ["Production.batchCount"]}),
                    ],
                ),
                actions=EventActions(state_delta={"last_cube": "Production", "temp:ephemeral": 1}),
            )
            ev_partial = Event(
                id="ev-p",
                author="enterprise_analytics_agent",
                timestamp=250.0,
                partial=True,
                content=types.Content(role="model", parts=[types.Part.from_text(text="...")]),
            )
            await svc1.append_event(sess, ev1)
            await svc1.append_event(sess, ev2)
            await svc1.append_event(sess, ev_partial)  # partial must not persist

            # Simulate process restart with a brand-new SqliteSessionService
            svc2 = SqliteSessionService(config=cfg)
            restored = await svc2.get_session(
                app_name="app1", user_id="alice", session_id="s-rt"
            )
            self.assertIsNotNone(restored)
            assert restored is not None
            self.assertEqual([e.id for e in restored.events], ["ev-1", "ev-2"])
            self.assertEqual(restored.events[0].content.parts[0].text, "Hi")
            self.assertEqual(restored.events[1].content.parts[0].function_call.name, "query_cube")
            self.assertEqual(restored.state["last_cube"], "Production")
            self.assertEqual(restored.state["app:global_flag"], True)
            self.assertEqual(restored.state["user:pref"], "bar")
            self.assertNotIn("temp:ephemeral", restored.state)

            # GetSessionConfig filtering
            recent = await svc2.get_session(
                app_name="app1",
                user_id="alice",
                session_id="s-rt",
                config=GetSessionConfig(num_recent_events=1),
            )
            assert recent is not None
            self.assertEqual([e.id for e in recent.events], ["ev-2"])

            # Listing & deletion (cascading events)
            listed = await svc2.list_sessions(app_name="app1", user_id="alice")
            self.assertEqual([s.id for s in listed.sessions], ["s-rt"])
            await svc2.delete_session(app_name="app1", user_id="alice", session_id="s-rt")
            self.assertIsNone(
                await svc2.get_session(app_name="app1", user_id="alice", session_id="s-rt")
            )

        asyncio.run(run())

    def test_03_transaction_rollback_and_expired_cleanup(self) -> None:
        cfg = SessionPersistenceConfig(db_path=self.db_path, ttl_seconds=1)
        svc = SqliteSessionService(config=cfg)
        ctx_store = SqliteAnalyticalContextStore(config=cfg, db=svc.db)

        async def setup() -> None:
            s = await svc.create_session(app_name="app1", user_id="u1", session_id="exp-s")
            await svc.append_event(
                s,
                Event(
                    id="e1",
                    author="user",
                    timestamp=time.time(),
                    content=types.Content(role="user", parts=[types.Part.from_text(text="hi")]),
                ),
            )

        asyncio.run(setup())
        ctx_store.upsert("u1", "exp-s", {"measures": ["Production.batchCount"]})

        # Rollback check
        def _bad_tx(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO analytical_contexts VALUES ('u2', 's2', '{}', 1.0, 9999999999.0);"
            )
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            svc.db.run_in_transaction(_bad_tx)
        self.assertIsNone(ctx_store.get("u2", "s2"))

        # Force expiration in DB
        def _expire(conn: sqlite3.Connection) -> None:
            conn.execute("UPDATE adk_sessions SET expires_at = 1.0;")
            conn.execute("UPDATE analytical_contexts SET expires_at = 1.0;")

        svc.db.run_in_transaction(_expire)

        self.assertIsNone(
            asyncio.run(svc.get_session(app_name="app1", user_id="u1", session_id="exp-s"))
        )
        self.assertIsNone(ctx_store.get("u1", "exp-s"))

        cleaned = svc.cleanup_expired()
        self.assertEqual(cleaned["deleted_sessions"], 1)
        self.assertEqual(cleaned["deleted_contexts"], 1)

    def test_04_restart_recovery_isolation_new_chat_and_failed_query_preservation(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/cubejs-api/v1/meta":
                return httpx.Response(200, json=FULL_8_META)
            if request.url.path == "/cubejs-api/v1/load":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"Production.plantName": "Chennai Plant", "Production.totalProductionQuantity": "1400"}
                        ]
                    },
                )
            return httpx.Response(404)

        cube_cfg = CubeConfig(
            api_url="http://mock-cube.local:4002",
            api_secret="test-secret",
            execution_mode="live",
            timeout_seconds=5.0,
            jwt_ttl_seconds=120,
        )
        set_cube_client(
            CubeClient(config=cube_cfg, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        )

        outer_self = self

        class _RestartRunner:
            def __init__(self, session_svc) -> None:
                self.session_svc = session_svc

            async def run_async(self, user_id: str, session_id: str, new_message):
                sess = await self.session_svc.get_session(
                    app_name="enterprise_analytics_agent", user_id=user_id, session_id=session_id
                )
                if sess is None:
                    sess = await self.session_svc.create_session(
                        app_name="enterprise_analytics_agent", user_id=user_id, session_id=session_id
                    )
                txt = new_message.parts[0].text
                if "fail_429" in txt:
                    raise RuntimeError("429 ResourceExhausted")
                if "only chennai" in txt.lower():
                    outer_self.assertIn("[SESSION ANALYTICAL CONTEXT", txt)
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                        filters=[{"member": "Production.plantName", "operator": "equals", "values": ["Chennai Plant"]}],
                    )
                else:
                    q = query_cube(
                        measures=["Production.totalProductionQuantity"],
                        dimensions=["Production.plantName"],
                    )
                fmt = result_formatter(q)
                ev = Event(
                    id=f"ev-{time.time_ns()}",
                    author=root_agent.name,
                    timestamp=time.time(),
                    content=types.Content(role="model", parts=[types.Part.from_text(text=txt)]),
                )
                await self.session_svc.append_event(sess, ev)
                yield _fake_event("query_cube", {}, q)
                yield _fake_event("result_formatter", {}, fmt)
                yield _fake_event(text="OK")

        # Boot 1
        app1 = create_app(session_db_path=self.db_path)
        app1.state.runner = _RestartRunner(app1.state.session_service)
        c1 = TestClient(app1)
        r1 = c1.post("/api/chat", json={"message": "Show production by plant", "session_id": "s-persist", "user_id": "default_user"})
        self.assertEqual(r1.status_code, 200)

        # Failed 429 turn must NOT overwrite persisted analytical context
        r_fail = c1.post("/api/chat", json={"message": "fail_429", "session_id": "s-persist", "user_id": "default_user"})
        self.assertEqual(r_fail.status_code, 429)

        # Boot 2 (simulated FastAPI restart on same SQLite file)
        app2 = create_app(session_db_path=self.db_path)
        app2.state.runner = _RestartRunner(app2.state.session_service)
        c2 = TestClient(app2)
        r2 = c2.post("/api/chat", json={"message": "Now show only Chennai.", "session_id": "s-persist", "user_id": "default_user"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["analytical_context"]["filters"][0]["values"], ["Chennai Plant"])

        # User isolation: viewer_user using same session_id cannot see default_user's context
        self.assertIsNone(app2.state.analytical_context_store.get("viewer_user", "s-persist"))
        # New Chat creates clean session without deleting s-persist
        r_new = c2.post("/api/chat", json={"message": "Show production by plant", "session_id": "s-new", "user_id": "default_user"})
        self.assertEqual(r_new.status_code, 200)
        self.assertIsNotNone(app2.state.analytical_context_store.get("default_user", "s-persist"))

    def test_05_concurrent_updates_and_sqlite_unavailable_503(self) -> None:
        cfg = SessionPersistenceConfig(db_path=self.db_path, ttl_seconds=3600)
        svc = SqliteSessionService(config=cfg)

        async def run_concurrent() -> None:
            s = await svc.create_session(app_name="app1", user_id="u1", session_id="conc-s")

            async def add_ev(i: int) -> None:
                await svc.append_event(
                    s,
                    Event(
                        id=f"ev-{i}",
                        author="user",
                        timestamp=float(i),
                        content=types.Content(role="user", parts=[types.Part.from_text(text=f"m{i}")]),
                    ),
                )

            await asyncio.gather(*(add_ev(i) for i in range(10)))
            restored = await svc.get_session(app_name="app1", user_id="u1", session_id="conc-s")
            assert restored is not None
            self.assertEqual(len(restored.events), 10)

        asyncio.run(run_concurrent())

        # SQLite unavailable -> /api/health reports error & /api/chat returns HTTP 503 (never silent fallback)
        bad_path = Path(self._tmp.name) / "occupied_dir"
        bad_path.mkdir()
        app_err = create_app(session_db_path=bad_path)
        client_err = TestClient(app_err)
        h = client_err.get("/api/health").json()
        self.assertEqual(h["status"], "degraded")
        self.assertFalse(h["persistence"]["ready"])
        self.assertEqual(h["persistence"]["status"], "error")
        self.assertNotIn(str(bad_path), json.dumps(h))

        chat_err = client_err.post("/api/chat", json={"message": "hello"})
        self.assertEqual(chat_err.status_code, 503)


if __name__ == "__main__":
    unittest.main()
