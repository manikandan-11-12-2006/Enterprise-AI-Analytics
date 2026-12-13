"""Zero-dependency Google ADK BaseLlm with local Ollama Plan B fallback."""

from __future__ import annotations

import contextvars
import json
import logging
import os
from typing import Any, AsyncGenerator

import httpx
from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import PrivateAttr

logger = logging.getLogger(__name__)

# Request-scoped tracker so FastAPI can label `llm_fallback: ollama (<model>)` accurately.
_LAST_LLM_PROVIDER: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "last_llm_provider", default=None
)


def reset_last_llm_provider() -> contextvars.Token[str | None]:
    """Reset the per-request LLM provider tracker."""
    return _LAST_LLM_PROVIDER.set(None)


def restore_last_llm_provider(token: contextvars.Token[str | None]) -> None:
    """Restore the per-request LLM provider tracker after turn completion."""
    _LAST_LLM_PROVIDER.reset(token)


def get_last_llm_provider() -> str | None:
    """Return the LLM provider label if fallback was used during the current turn."""
    return _LAST_LLM_PROVIDER.get()


def _is_retryable_gemini_error(exc: Exception) -> bool:
    """Return True for transient upstream Gemini errors (503/500/502/504/429)."""
    exc_name = type(exc).__name__
    msg = str(exc).lower()
    if exc_name in {"ServerError", "ResourceExhausted"}:
        return True
    return any(
        marker in msg
        for marker in (
            "503",
            "502",
            "504",
            "500",
            "unavailable",
            "high demand",
            "overloaded",
            "429",
            "resourceexhausted",
            "rate limit",
            "quota",
            "thought_signature",
        )
    )


def _schema_to_dict(schema: Any) -> dict[str, Any]:
    """Convert google.genai Schema/Pydantic object to a plain JSON-Schema dict for Ollama."""
    if schema is None:
        return {"type": "object", "properties": {}}
    if isinstance(schema, dict):
        return schema
    if hasattr(schema, "model_dump"):
        raw = schema.model_dump(exclude_none=True)
    elif hasattr(schema, "to_json_dict"):
        raw = schema.to_json_dict()
    else:
        return {"type": "object", "properties": {}}

    def _normalize(node: Any) -> Any:
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k == "type" and isinstance(v, str):
                    out[k] = v.lower()
                else:
                    out[k] = _normalize(v)
            return out
        if isinstance(node, list):
            return [_normalize(item) for item in node]
        return node

    return _normalize(raw)


def _adk_request_to_ollama_payload(
    llm_request: LlmRequest,
    ollama_model: str,
) -> dict[str, Any]:
    """Translate ADK LlmRequest (system, history, tool calls/responses, tools) to Ollama /api/chat JSON."""
    messages: list[dict[str, Any]] = []

    sys_inst = getattr(getattr(llm_request, "config", None), "system_instruction", None)
    if sys_inst:
        if isinstance(sys_inst, str):
            sys_text = sys_inst
        elif hasattr(sys_inst, "parts"):
            sys_text = "\n".join(
                getattr(p, "text", "") for p in (sys_inst.parts or []) if getattr(p, "text", None)
            )
        else:
            sys_text = str(sys_inst)
        if sys_text.strip():
            messages.append({"role": "system", "content": sys_text.strip()})

    for content in llm_request.contents or []:
        role = getattr(content, "role", "user") or "user"
        parts = getattr(content, "parts", None) or []

        text_chunks: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        tool_responses: list[dict[str, Any]] = []

        for part in parts:
            text = getattr(part, "text", None)
            if text:
                text_chunks.append(text)
            fn_call = getattr(part, "function_call", None)
            if fn_call:
                tool_calls.append(
                    {
                        "function": {
                            "name": fn_call.name,
                            "arguments": dict(fn_call.args or {}),
                        }
                    }
                )
            fn_resp = getattr(part, "function_response", None)
            if fn_resp:
                tool_responses.append(
                    {
                        "role": "tool",
                        "content": json.dumps(dict(fn_resp.response or {}), default=str),
                    }
                )

        if tool_responses:
            messages.extend(tool_responses)
        if text_chunks or tool_calls:
            msg: dict[str, Any] = {
                "role": "assistant" if role == "model" else role,
                "content": "\n".join(text_chunks),
            }
            if tool_calls:
                msg["tool_calls"] = tool_calls
            messages.append(msg)

    ollama_tools: list[dict[str, Any]] = []
    for tool_name, tool_obj in (getattr(llm_request, "tools_dict", None) or {}).items():
        decl = tool_obj._get_declaration() if hasattr(tool_obj, "_get_declaration") else None
        description = getattr(decl, "description", None) or getattr(tool_obj, "description", "") or ""
        params = _schema_to_dict(getattr(decl, "parameters", None))
        ollama_tools.append(
            {
                "type": "function",
                "function": {
                    "name": tool_name,
                    "description": description,
                    "parameters": params,
                },
            }
        )

    payload: dict[str, Any] = {
        "model": ollama_model,
        "messages": messages,
        "stream": False,
    }
    if ollama_tools:
        payload["tools"] = ollama_tools
    return payload


def _ollama_response_to_adk(data: dict[str, Any], ollama_model: str) -> LlmResponse:
    """Convert Ollama /api/chat JSON response to an ADK LlmResponse."""
    msg = data.get("message") or {}
    parts: list[types.Part] = []

    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        name = fn.get("name")
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if name:
            parts.append(types.Part.from_function_call(name=name, args=dict(args)))

    text = msg.get("content")
    if isinstance(text, str) and text.strip():
        parts.append(types.Part.from_text(text=text))

    if not parts:
        parts.append(types.Part.from_text(text=""))

    return LlmResponse(
        model_version=f"ollama/{ollama_model}",
        content=types.Content(role="model", parts=parts),
        turn_complete=True,
        custom_metadata={"llm_provider": "ollama_fallback", "ollama_model": ollama_model},
    )


class ResilientGeminiWithOllamaFallback(BaseLlm):
    """ADK BaseLlm using Gemini as primary and local Ollama (/api/chat) as Plan B fallback."""

    ollama_model: str = "qwen2.5:7b"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_timeout_seconds: float = 60.0
    _gemini: Gemini = PrivateAttr()

    def model_post_init(self, __context: Any) -> None:
        self._gemini = Gemini(model=self.model)

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        fallback_enabled = os.getenv("OLLAMA_FALLBACK_ENABLED", "true").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        force_ollama = os.getenv("OLLAMA_FALLBACK_FORCE", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        ollama_model = os.getenv("OLLAMA_MODEL", self.ollama_model).strip() or self.ollama_model
        ollama_url = (
            os.getenv("OLLAMA_BASE_URL", self.ollama_base_url).strip().rstrip("/")
            or self.ollama_base_url
        )
        ollama_timeout = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", str(self.ollama_timeout_seconds)))

        use_ollama_for_turn = force_ollama or (_LAST_LLM_PROVIDER.get() is not None)
        if not use_ollama_for_turn:
            try:
                async for resp in self._gemini.generate_content_async(llm_request, stream=stream):
                    yield resp
                return
            except Exception as exc:
                if not (fallback_enabled and _is_retryable_gemini_error(exc)):
                    raise
                logger.warning(
                    "Gemini upstream error (%s); falling back to local Ollama model '%s'.",
                    type(exc).__name__,
                    ollama_model,
                )
                gemini_exc = exc
        else:
            gemini_exc = RuntimeError("OLLAMA_FALLBACK_ACTIVE")

        payload = _adk_request_to_ollama_payload(llm_request, ollama_model=ollama_model)
        try:
            async with httpx.AsyncClient(timeout=ollama_timeout) as client:
                r = await client.post(f"{ollama_url}/api/chat", json=payload)
                r.raise_for_status()
                data = r.json()
        except Exception as ollama_exc:
            raise RuntimeError(
                f"Primary Gemini failed ({type(gemini_exc).__name__}) and local Ollama Plan B "
                f"({ollama_model}) is unavailable ({type(ollama_exc).__name__})."
            ) from gemini_exc

        _LAST_LLM_PROVIDER.set(f"llm_fallback: ollama ({ollama_model})")
        yield _ollama_response_to_adk(data, ollama_model=ollama_model)
