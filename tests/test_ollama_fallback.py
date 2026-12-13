"""Unit tests for the zero-dependency ADK Ollama Plan B fallback adapter."""

from __future__ import annotations

import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from enterprise_analytics_agent.ollama_fallback import (
    ResilientGeminiWithOllamaFallback,
    _adk_request_to_ollama_payload,
    _ollama_response_to_adk,
    get_last_llm_provider,
    reset_last_llm_provider,
    restore_last_llm_provider,
)
from enterprise_analytics_agent.tools import ontology_lookup


class _DummyServerError(Exception):
    pass


class TestOllamaFallbackAdapter(unittest.IsolatedAsyncioTestCase):
    async def test_1_gemini_primary_success_does_not_call_ollama(self) -> None:
        adapter = ResilientGeminiWithOllamaFallback(model="gemini-2.5-flash")
        expected = LlmResponse(
            content=types.Content(role="model", parts=[types.Part.from_text(text="Primary OK")])
        )

        async def _fake_gemini(req, stream=False):
            yield expected

        req = LlmRequest(contents=[types.Content(role="user", parts=[types.Part.from_text(text="Hi")])])
        token = reset_last_llm_provider()
        try:
            with patch.object(Gemini, "generate_content_async", side_effect=_fake_gemini):
                out = [r async for r in adapter.generate_content_async(req)]
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0].content.parts[0].text, "Primary OK")
            self.assertIsNone(get_last_llm_provider())
        finally:
            restore_last_llm_provider(token)

    async def test_2_gemini_503_falls_back_to_ollama_with_tool_calls(self) -> None:
        adapter = ResilientGeminiWithOllamaFallback(model="gemini-2.5-flash", ollama_model="qwen2.5:7b")

        async def _failing_gemini(req, stream=False):
            raise _DummyServerError("503 UNAVAILABLE. high demand")
            yield  # pragma: no cover

        mock_resp = httpx.Response(
            200,
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/chat"),
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "ontology_lookup",
                                "arguments": {"business_term": "Braking_System_001"},
                            }
                        }
                    ],
                }
            },
        )

        req = LlmRequest(
            contents=[types.Content(role="user", parts=[types.Part.from_text(text="Check Braking_System_001")])],
        )
        token = reset_last_llm_provider()
        try:
            with patch.object(Gemini, "generate_content_async", side_effect=_failing_gemini):
                with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_resp)):
                    out = [r async for r in adapter.generate_content_async(req)]
            self.assertEqual(len(out), 1)
            fn_call = out[0].content.parts[0].function_call
            self.assertEqual(fn_call.name, "ontology_lookup")
            self.assertEqual(fn_call.args["business_term"], "Braking_System_001")
            self.assertEqual(get_last_llm_provider(), "llm_fallback: ollama (qwen2.5:7b)")
        finally:
            restore_last_llm_provider(token)

    async def test_3_fail_closed_when_both_gemini_and_ollama_unavailable(self) -> None:
        adapter = ResilientGeminiWithOllamaFallback(model="gemini-2.5-flash", ollama_model="qwen2.5:7b")

        async def _failing_gemini(req, stream=False):
            raise _DummyServerError("503 UNAVAILABLE")
            yield  # pragma: no cover

        req = LlmRequest(contents=[types.Content(role="user", parts=[types.Part.from_text(text="Hi")])])
        with patch.object(Gemini, "generate_content_async", side_effect=_failing_gemini):
            with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=httpx.ConnectError("down"))):
                with self.assertRaises(RuntimeError) as ctx:
                    _ = [r async for r in adapter.generate_content_async(req)]
        self.assertIn("Ollama Plan B", str(ctx.exception))

    def test_4_payload_and_response_translation_with_adk_tool(self) -> None:
        from google.adk.tools import FunctionTool

        tool = FunctionTool(func=ontology_lookup)
        req = LlmRequest(
            contents=[types.Content(role="user", parts=[types.Part.from_text(text="Test")])],
            config=types.GenerateContentConfig(system_instruction="Be accurate."),
            tools_dict={"ontology_lookup": tool},
        )
        payload = _adk_request_to_ollama_payload(req, ollama_model="qwen2.5:7b")
        self.assertEqual(payload["model"], "qwen2.5:7b")
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertEqual(payload["tools"][0]["function"]["name"], "ontology_lookup")

        adk_resp = _ollama_response_to_adk(
            {"message": {"role": "assistant", "content": "Grounded answer."}},
            ollama_model="qwen2.5:7b",
        )
        self.assertEqual(adk_resp.content.parts[0].text, "Grounded answer.")


if __name__ == "__main__":
    unittest.main()
