"""Regression tests for tool orchestration, runtime ontology evidence, and Cube execution states."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from backend.api import create_app
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.ollama_fallback import (
    ResilientGeminiWithOllamaFallback,
    reset_last_llm_provider,
    restore_last_llm_provider,
)
from enterprise_analytics_agent.tools import (
    cube_metadata_lookup,
    ontology_lookup,
    query_cube,
    result_formatter,
)


def _make_fake_event(tool_name: str | None = None, tool_args: dict | None = None, tool_resp: dict | None = None, text: str | None = None):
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


class _ScriptedRunner:
    def __init__(self, script_fn) -> None:
        self._script_fn = script_fn

    async def run_async(self, user_id: str, session_id: str, new_message):
        question = new_message.parts[0].text
        for ev in self._script_fn(question):
            yield ev


class TestToolOrchestrationAndEvidence(unittest.TestCase):
    def test_1_metadata_only_execution_state_and_no_ontology_lookup(self) -> None:
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        self.assertEqual(meta["execution_status"], "metadata_validated_only_not_executed")
        self.assertFalse(meta["query_executed"])
        self.assertIn("query_cube", meta["next_step"])

        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [
                _make_fake_event("cube_metadata_lookup", {"measures": ["Orders.totalRevenue"]}, meta),
                _make_fake_event(text="Metadata validated only."),
            ]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Validate Orders.totalRevenue metadata"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["cube_execution_status"], "metadata_only")
        self.assertIsNone(ev["data_source"])
        self.assertEqual(ev["metadata_backend"], "synthetic_cube_core")
        self.assertEqual(ev["requested_cube_members"]["measures"], ["Orders.totalRevenue"])
        # Ontology tool was NOT invoked, yet runtime active ontology is reported accurately
        self.assertEqual(ev["ontology_tool_status"], "not_invoked")
        self.assertEqual(ev["tool_execution_status"], "not_invoked")
        self.assertEqual(ev["retrieval_result_count"], 0)
        self.assertTrue(ev["active_ontology_name"])

    def test_2_cube_query_execution_with_ontology_not_invoked(self) -> None:
        qr = query_cube(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        fmt = result_formatter(qr)
        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [
                _make_fake_event("query_cube", {}, qr),
                _make_fake_event("result_formatter", {}, fmt),
                _make_fake_event(text="Executed Cube query."),
            ]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Show revenue by region"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["cube_execution_status"], "executed")
        self.assertEqual(ev["data_source"], "synthetic_cube_core")
        self.assertGreater(ev["row_count"], 0)
        self.assertEqual(ev["ontology_tool_status"], "not_invoked")
        self.assertEqual(ev["retrieval_result_count"], 0)
        self.assertTrue(ev["active_ontology_name"])

    def test_3_both_cube_and_ontology_tools_executed(self) -> None:
        ont = ontology_lookup("total revenue")
        meta = cube_metadata_lookup(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        qr = query_cube(measures=["Orders.totalRevenue"], dimensions=["Orders.region"])
        fmt = result_formatter(qr)
        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [
                _make_fake_event("ontology_lookup", {"business_term": "total revenue"}, ont),
                _make_fake_event("cube_metadata_lookup", {}, meta),
                _make_fake_event("query_cube", {}, qr),
                _make_fake_event("result_formatter", {}, fmt),
                _make_fake_event(text="Combined Cube and ontology response."),
            ]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Show total revenue by region"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["cube_execution_status"], "executed")
        self.assertEqual(ev["ontology_tool_status"], "executed")
        self.assertGreater(ev["retrieval_result_count"], 0)
        self.assertEqual(ev["data_source"], "synthetic_cube_core")

    def test_4_failed_cube_execution_reports_failed_status(self) -> None:
        bad_qr = query_cube(measures=["Orders.nonExistentMetric"])
        app = create_app()
        app.state.runner = _ScriptedRunner(
            lambda q: [
                _make_fake_event("query_cube", {}, bad_qr),
                _make_fake_event(text="Unsupported member rejected."),
            ]
        )
        client = TestClient(app)
        resp = client.post("/api/chat", json={"message": "Show profit margin"})
        self.assertEqual(resp.status_code, 200)
        ev = resp.json()["evidence"]
        self.assertEqual(ev["cube_execution_status"], "failed")
        self.assertEqual(ev["ontology_tool_status"], "not_invoked")


class TestOllamaMultiStepExecution(unittest.IsolatedAsyncioTestCase):
    async def test_5_ollama_fallback_multistep_metadata_to_query_cube(self) -> None:
        adapter = ResilientGeminiWithOllamaFallback(model="gemini-2.5-flash", ollama_model="qwen2.5:7b")

        async def _failing_gemini(req, stream=False):
            raise RuntimeError("429 ResourceExhausted")
            yield  # pragma: no cover

        step1_resp = httpx.Response(
            200,
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/chat"),
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "cube_metadata_lookup",
                                "arguments": {"measures": ["Production.totalProductionQuantity"], "dimensions": ["Production.plantName"]},
                            }
                        }
                    ],
                }
            },
        )
        step2_resp = httpx.Response(
            200,
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/chat"),
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "query_cube",
                                "arguments": {"measures": ["Production.totalProductionQuantity"], "dimensions": ["Production.plantName"]},
                            }
                        }
                    ],
                }
            },
        )

        req1 = LlmRequest(contents=[types.Content(role="user", parts=[types.Part.from_text(text="Show production by plant")])])
        req2 = LlmRequest(contents=[types.Content(role="user", parts=[types.Part.from_text(text="Now call query_cube")])])
        token = reset_last_llm_provider()
        try:
            with patch.object(Gemini, "generate_content_async", side_effect=_failing_gemini):
                with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=[step1_resp, step2_resp])):
                    out1 = [r async for r in adapter.generate_content_async(req1)]
                    out2 = [r async for r in adapter.generate_content_async(req2)]
            self.assertEqual(out1[0].content.parts[0].function_call.name, "cube_metadata_lookup")
            self.assertEqual(out2[0].content.parts[0].function_call.name, "query_cube")
        finally:
            restore_last_llm_provider(token)


if __name__ == "__main__":
    unittest.main()
