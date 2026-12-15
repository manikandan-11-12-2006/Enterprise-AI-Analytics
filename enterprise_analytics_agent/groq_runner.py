"""Direct, token-budgeted Groq tool-calling runner that mirrors ADK outputs."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from typing import Any

import httpx
from google.adk.tools import FunctionTool

from .ollama_fallback import _schema_to_dict
from .tools import (
    cube_metadata_lookup,
    ontology_lookup,
    query_cube,
    result_formatter,
)

logger = logging.getLogger(__name__)

_TOOL_FUNCS: dict[str, Any] = {
    "ontology_lookup": ontology_lookup,
    "cube_metadata_lookup": cube_metadata_lookup,
    "query_cube": query_cube,
    "result_formatter": result_formatter,
}

_GROQ_SYSTEM_PROMPT = """
You are `enterprise_analytics_agent`, an Enterprise AI Analytics Assistant.
Answer automotive enterprise intelligence questions using the RDF/OWL ontology and Cube analytics tools.

STRICT RULES:
1. NEVER invent numbers, dates, metrics, or Cube members.
2. For business data questions, follow this workflow:
   a) Call `ontology_lookup` to resolve terminology and candidate Cubes.
   b) Call `cube_metadata_lookup({})` (with empty args `{}` for discovery) to verify exact measure, dimension, segment, and time-dimension names. Never stop after `cube_metadata_lookup` alone.
   c) Call `query_cube` with verified Cube members.
   d) Call `result_formatter` on the returned query result to compute summaries and charts.
3. Keep plant/product totals at their exact grain without adding child dimensions like `Quality.defectType`.
4. For diagnostic/ontology questions, call `ontology_lookup` (with `include_traceability=True` when relevant) and cite only returned ontology facts and evidence.
5. For simple greetings or capability questions, reply directly without calling tools.
6. Present a clear, concise answer grounded strictly in the tool outputs.
""".strip()


def _build_openai_tools() -> list[dict[str, Any]]:
    """Build OpenAI-compatible tool declarations from the 4 EAA tool functions."""
    tools: list[dict[str, Any]] = []
    for name, fn in _TOOL_FUNCS.items():
        ft = FunctionTool(fn)
        decl = ft._get_declaration()
        description = (getattr(decl, "description", None) or fn.__doc__ or "").strip()
        if len(description) > 500:
            description = description[:497] + "..."
        params = _schema_to_dict(getattr(decl, "parameters", None))
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": params,
                },
            }
        )
    return tools


def _compact_tool_result_for_llm(tool_name: str, result: dict[str, Any], max_chars: int = 3800) -> str:
    """Compact tool output for Groq's token budget while preserving full data for the UI."""
    if not isinstance(result, dict):
        return json.dumps(result, default=str)[:max_chars]

    compact: dict[str, Any]
    if tool_name == "ontology_lookup":
        matches = [
            {
                "label": m.get("label") or m.get("name"),
                "type": m.get("type"),
                "cube_mapping": m.get("cube_mapping"),
                "description": (m.get("description") or "")[:160],
            }
            for m in (result.get("matched_entities") or [])[:8]
            if isinstance(m, dict)
        ]
        compact = {
            "status": result.get("status"),
            "available_cubes": result.get("available_cubes"),
            "cube_compatible": result.get("cube_compatible"),
            "matched_entities": matches,
            "traceability_paths": (result.get("traceability_paths") or [])[:5],
            "hypothesis_evidence": (result.get("hypothesis_evidence") or [])[:5],
            "diagnostic_code_association_type": result.get("diagnostic_code_association_type"),
            "root_cause_confirmed": result.get("root_cause_confirmed"),
            "error": result.get("error"),
        }
    elif tool_name == "cube_metadata_lookup":
        sup = result.get("supported_catalog") or {}
        def _member_names(bucket: Any, limit: int = 80) -> list[str]:
            if isinstance(bucket, dict):
                return list(bucket.keys())[:limit]
            if isinstance(bucket, list):
                return [x.get("name") if isinstance(x, dict) else str(x) for x in bucket[:limit]]
            return []
        compact = {
            "valid": result.get("valid"),
            "execution_status": result.get("execution_status"),
            "unsupported_members": result.get("unsupported_members"),
            "measures": _member_names(sup.get("measures")),
            "dimensions": _member_names(sup.get("dimensions")),
            "segments": _member_names(sup.get("segments")),
            "time_dimensions": _member_names(sup.get("time_dimensions") or sup.get("timeDimensions")),
            "next_step": result.get("next_step"),
            "error": result.get("error"),
        }
    elif tool_name == "query_cube":
        rows = result.get("data") or []
        compact = {
            "execution_status": result.get("execution_status"),
            "data_source": result.get("data_source"),
            "row_count": result.get("row_count", len(rows) if isinstance(rows, list) else 0),
            "query": result.get("query"),
            "data": rows[:25] if isinstance(rows, list) else rows,
            "error": result.get("error"),
            "code": result.get("code"),
        }
    elif tool_name == "result_formatter":
        compact = {
            "summary": result.get("summary"),
            "grand_totals": result.get("grand_totals"),
            "calculated_defect_ratios": result.get("calculated_defect_ratios"),
            "aggregation_warnings": result.get("aggregation_warnings"),
            "grand_total_safe": result.get("grand_total_safe"),
            "chart_type": result.get("chart_type"),
            "row_count": result.get("row_count"),
            "error": result.get("error"),
        }
    else:
        compact = result

    text = json.dumps({k: v for k, v in compact.items() if v is not None}, default=str)
    if len(text) > max_chars:
        text = text[: max_chars - 3] + "..."
    return text


async def run_groq_analytics_turn(
    *,
    prompt_text: str,
    history_turns: list[dict[str, str]] | None = None,
    max_steps: int = 8,
) -> dict[str, Any]:
    """Execute a complete multi-step tool-calling analytics turn via Groq."""
    groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")

    groq_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
    groq_base_url = (
        os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
        or "https://api.groq.com/openai/v1"
    )
    groq_timeout = float(os.getenv("GROQ_TIMEOUT_SECONDS", "45.0"))

    messages: list[dict[str, Any]] = [{"role": "system", "content": _GROQ_SYSTEM_PROMPT}]
    for turn in (history_turns or [])[-4:]:
        u = (turn.get("user_message") or "").strip()
        a = (turn.get("assistant_message") or "").strip()
        if u:
            messages.append({"role": "user", "content": u[:500]})
        if a:
            messages.append({"role": "assistant", "content": a[:800]})
    messages.append({"role": "user", "content": prompt_text})

    tools_schema = _build_openai_tools()
    tool_calls_log: list[dict[str, Any]] = []
    ontology_contexts: list[dict[str, Any]] = []
    cube_metadata: dict[str, Any] | None = None
    query_result: dict[str, Any] | None = None
    formatted_result: dict[str, Any] | None = None
    answer_parts: list[str] = []

    async with httpx.AsyncClient(timeout=groq_timeout) as client:
        for _step in range(max_steps):
            payload = {
                "model": groq_model,
                "messages": messages,
                "tools": tools_schema,
                "tool_choice": "auto",
                "temperature": 0.1,
                "stream": False,
            }
            resp = await client.post(
                f"{groq_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {groq_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code in {429, 503}:
                fallback_model = "openai/gpt-oss-20b" if payload["model"] != "openai/gpt-oss-20b" else "qwen/qwen3.8-27b"
                logger.warning("Groq %s returned %s; retrying with %s", payload["model"], resp.status_code, fallback_model)
                await asyncio.sleep(2.0)
                payload["model"] = fallback_model
                resp = await client.post(
                    f"{groq_base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"Groq API error {resp.status_code}: {resp.text[:500]}")

            data = resp.json()
            choices = data.get("choices") or []
            msg = (choices[0].get("message") if choices else None) or {}
            tc_list = msg.get("tool_calls") or []
            content_text = msg.get("content") or ""

            if not tc_list:
                if content_text.strip():
                    answer_parts.append(content_text.strip())
                break

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": content_text if content_text else None,
                "tool_calls": tc_list,
            }
            messages.append(assistant_msg)

            for idx, tc in enumerate(tc_list):
                fn_info = tc.get("function") or {}
                fn_name = fn_info.get("name") or ""
                raw_args = fn_info.get("arguments") or "{}"
                call_id = tc.get("id") or f"call_{_step}_{idx}"

                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {}
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}

                tool_calls_log.append({"name": fn_name, "args": dict(parsed_args)})

                fn = _TOOL_FUNCS.get(fn_name)
                if fn is None:
                    result_obj: dict[str, Any] = {"error": f"Unknown tool: {fn_name}"}
                else:
                    try:
                        sig = inspect.signature(fn)
                        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                            call_args = parsed_args
                        else:
                            call_args = {k: v for k, v in parsed_args.items() if k in sig.parameters}
                        result_obj = await asyncio.to_thread(fn, **call_args)
                    except Exception as exc:
                        logger.warning("Groq tool %s failed: %s", fn_name, exc)
                        result_obj = {"error": f"{type(exc).__name__}: {exc}"}

                if isinstance(result_obj, dict):
                    if fn_name == "ontology_lookup":
                        ontology_contexts.append(result_obj)
                    elif fn_name == "cube_metadata_lookup":
                        cube_metadata = result_obj
                    elif fn_name == "query_cube":
                        query_result = result_obj
                    elif fn_name == "result_formatter":
                        formatted_result = result_obj

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": _compact_tool_result_for_llm(fn_name, result_obj),
                    }
                )

    return {
        "tool_calls": tool_calls_log,
        "ontology_contexts": ontology_contexts,
        "cube_metadata": cube_metadata,
        "query_result": query_result,
        "formatted_result": formatted_result,
        "answer_parts": answer_parts,
        "model": groq_model,
    }
