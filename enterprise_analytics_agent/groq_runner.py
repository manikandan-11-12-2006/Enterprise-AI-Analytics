"""Direct, token-budgeted Groq tool-calling runner (2-call fast path) that mirrors ADK outputs."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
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
Ontology context and the verified Cube catalog are ALREADY pre-loaded below for you.

STRICT RULES:
1. NEVER invent numbers, dates, metrics, or Cube members.
2. For simple greetings or capability questions, reply directly without calling tools.
3. For ontology-only or diagnostic questions that do not require aggregated Cube metrics, reply directly using ONLY the pre-loaded ontology facts and evidence.
4. For quantitative/business data questions, call `query_cube(measures=["Cube.measure"], dimensions=["Cube.dimension"])` ONCE using ONLY exact fully-qualified `CubeName.memberName` strings (e.g. `Quality.batchNumber`, NEVER bare `batchNumber`) from `[PRELOADED CUBE_METADATA_LOOKUP]`. Never put a segment (like `Quality.criticalDefects`) in `measures`; pass segments in `segments=[...]` paired with a measure like `Quality.totalDefectQuantity`. `result_formatter` will run automatically after `query_cube`.
5. Keep plant/product totals at their exact grain without adding child dimensions like `Quality.defectType`.
6. Present a clear, concise answer grounded strictly in the tool outputs.
""".strip()

_GREETING_RE = re.compile(r"^\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|who\s+are\s+you|what\s+can\s+you\s+do)\b", re.I)


def _extract_user_question(prompt_text: str) -> str:
    marker = "User question:"
    if marker in prompt_text:
        return prompt_text.split(marker, 1)[1].strip()
    return prompt_text.strip()


def _build_openai_tools(names: list[str] | None = None) -> list[dict[str, Any]]:
    """Build OpenAI-compatible tool declarations for the requested EAA tool functions."""
    tools: list[dict[str, Any]] = []
    target_names = names or list(_TOOL_FUNCS.keys())
    for name in target_names:
        fn = _TOOL_FUNCS[name]
        ft = FunctionTool(fn)
        decl = ft._get_declaration()
        description = (getattr(decl, "description", None) or fn.__doc__ or "").strip()
        if len(description) > 400:
            description = description[:397] + "..."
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
        raw_matches = result.get("matches") or result.get("matched_entities") or []
        matches = [
            {
                "label": m.get("label") or m.get("name"),
                "name": m.get("name"),
                "type": m.get("type"),
                "cube_mapping": m.get("cube_mapping") or m.get("cube_mappings"),
                "description": (m.get("description") or m.get("comment") or "")[:140],
            }
            for m in raw_matches[:6]
            if isinstance(m, dict)
        ]
        trace = result.get("cross_domain_trace") or {}
        trace_rows = (
            trace.get("sparql_trace_rows")[:3]
            if isinstance(trace, dict) and isinstance(trace.get("sparql_trace_rows"), list)
            else None
        )
        compact = {
            "found": result.get("found"),
            "message": result.get("message"),
            "available_cubes": result.get("available_cubes"),
            "cube_compatible": result.get("cube_compatible"),
            "matches": matches,
            "hypothesis_evidence": (result.get("hypothesis_evidence") or [])[:4],
            "cross_domain_trace_rows": trace_rows,
            "error": result.get("error"),
        }
    elif tool_name == "cube_metadata_lookup":
        sup = result.get("supported_catalog") or {}

        def _member_names(bucket: Any, limit: int = 200) -> list[str]:
            if isinstance(bucket, dict):
                return list(bucket.keys())[:limit]
            if isinstance(bucket, list):
                return [x.get("name") if isinstance(x, dict) else str(x) for x in bucket[:limit]]
            return []

        compact = {
            "valid": result.get("valid"),
            "execution_status": result.get("execution_status"),
            "measures": _member_names(sup.get("measures")),
            "time_dimensions": _member_names(sup.get("time_dimensions") or sup.get("timeDimensions")),
            "dimensions": _member_names(sup.get("dimensions")),
            "segments": _member_names(sup.get("segments")),
            "error": result.get("error"),
        }
    elif tool_name == "query_cube":
        rows = result.get("rows") or result.get("data") or []
        compact = {
            "status": result.get("status"),
            "execution_status": result.get("execution_status"),
            "data_source": result.get("data_source"),
            "row_count": result.get("row_count", len(rows) if isinstance(rows, list) else 0),
            "query": result.get("query"),
            "rows": rows[:25] if isinstance(rows, list) else rows,
            "unsupported_members": result.get("unsupported_members"),
            "message": result.get("message"),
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


async def _call_groq_with_fallback(
    client: httpx.AsyncClient,
    *,
    groq_base_url: str,
    groq_api_key: str,
    primary_model: str,
    payload: dict[str, Any],
) -> httpx.Response:
    """Call Groq chat completions with fast fallback across active models on 429/503/400."""
    candidates = list(dict.fromkeys([primary_model, "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]))
    resp: httpx.Response | None = None
    for attempt_model in candidates:
        payload["model"] = attempt_model
        resp = await client.post(
            f"{groq_base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {groq_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code not in {429, 503} and not (
            resp.status_code == 400 and "tool_use_failed" in resp.text
        ):
            return resp
        logger.warning("Groq %s returned %s; trying next model", attempt_model, resp.status_code)
        await asyncio.sleep(0.3)
    assert resp is not None
    return resp


async def run_groq_analytics_turn(
    *,
    prompt_text: str,
    history_turns: list[dict[str, str]] | None = None,
    max_steps: int = 5,
) -> dict[str, Any]:
    """Execute a 2-call fast-path analytics turn via Groq while mirroring ADK outputs."""
    groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")

    groq_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
    groq_base_url = (
        os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
        or "https://api.groq.com/openai/v1"
    )
    groq_timeout = float(os.getenv("GROQ_TIMEOUT_SECONDS", "45.0"))

    user_q = _extract_user_question(prompt_text)
    is_greeting = bool(_GREETING_RE.match(user_q)) and len(user_q.split()) <= 8

    tool_calls_log: list[dict[str, Any]] = []
    ontology_contexts: list[dict[str, Any]] = []
    cube_metadata: dict[str, Any] | None = None
    query_result: dict[str, Any] | None = None
    formatted_result: dict[str, Any] | None = None
    answer_parts: list[str] = []

    preloaded_context = ""
    if not is_greeting:
        ont_res, meta_res = await asyncio.gather(
            asyncio.to_thread(ontology_lookup, user_q, True),
            asyncio.to_thread(cube_metadata_lookup),
        )
        tool_calls_log.append({"name": "ontology_lookup", "args": {"term": user_q, "include_traceability": True}})
        tool_calls_log.append({"name": "cube_metadata_lookup", "args": {}})
        if isinstance(ont_res, dict):
            ontology_contexts.append(ont_res)
        if isinstance(meta_res, dict):
            cube_metadata = meta_res

        ont_compact = _compact_tool_result_for_llm("ontology_lookup", ont_res, max_chars=2200)
        meta_compact = _compact_tool_result_for_llm("cube_metadata_lookup", meta_res, max_chars=5000)
        preloaded_context = (
            f"\n\n[PRELOADED ONTOLOGY_LOOKUP]: {ont_compact}"
            f"\n[PRELOADED CUBE_METADATA_LOOKUP]: {meta_compact}"
        )

    messages: list[dict[str, Any]] = [{"role": "system", "content": _GROQ_SYSTEM_PROMPT}]
    for turn in (history_turns or [])[-3:]:
        u = (turn.get("user_message") or "").strip()
        a = (turn.get("assistant_message") or "").strip()
        if u:
            messages.append({"role": "user", "content": u[:400]})
        if a:
            messages.append({"role": "assistant", "content": a[:600]})
    messages.append({"role": "user", "content": f"{prompt_text}{preloaded_context}"})

    tools_schema = _build_openai_tools(["query_cube"])

    async with httpx.AsyncClient(timeout=groq_timeout) as client:
        for _step in range(max_steps):
            payload: dict[str, Any] = {
                "model": groq_model,
                "messages": messages,
                "temperature": 0.1,
                "stream": False,
            }
            if not is_greeting:
                payload["tools"] = tools_schema
                payload["tool_choice"] = "auto"

            resp = await _call_groq_with_fallback(
                client,
                groq_base_url=groq_base_url,
                groq_api_key=groq_api_key,
                primary_model=groq_model,
                payload=payload,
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

            messages.append(
                {
                    "role": "assistant",
                    "content": content_text if content_text else None,
                    "tool_calls": tc_list,
                }
            )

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
                    parsed_args = dict(raw_args)
                else:
                    parsed_args = {}

                if fn_name == "query_cube":
                    if isinstance(parsed_args.get("query"), dict):
                        nested = parsed_args.pop("query")
                        parsed_args = {**nested, **parsed_args}
                    if "measure" in parsed_args and "measures" not in parsed_args:
                        m = parsed_args.pop("measure")
                        parsed_args["measures"] = [m] if isinstance(m, str) else m
                    if "dimension" in parsed_args and "dimensions" not in parsed_args:
                        d = parsed_args.pop("dimension")
                        parsed_args["dimensions"] = [d] if isinstance(d, str) else d

                tool_calls_log.append({"name": fn_name, "args": dict(parsed_args)})

                fn = _TOOL_FUNCS.get(fn_name)
                if fn is None:
                    result_obj: dict[str, Any] = {"error": f"Unknown tool: {fn_name}"}
                else:
                    try:
                        sig = inspect.signature(fn)
                        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                            call_args = dict(parsed_args)
                        else:
                            call_args = {k: v for k, v in parsed_args.items() if k in sig.parameters}
                        result_obj = await asyncio.to_thread(fn, **call_args)
                    except Exception as exc:
                        logger.warning("Groq tool %s failed: %s", fn_name, exc)
                        result_obj = {"error": f"{type(exc).__name__}: {exc}"}

                if isinstance(result_obj, dict):
                    if fn_name == "ontology_lookup":
                        ontology_contexts.append(result_obj)
                    elif fn_name == "query_cube":
                        query_result = result_obj
                        # Auto-run result_formatter in Python to save an extra LLM round-trip
                        if result_obj.get("status") == "success" and not result_obj.get("error"):
                            try:
                                fmt_res = await asyncio.to_thread(result_formatter, query_result=result_obj)
                                if isinstance(fmt_res, dict):
                                    formatted_result = fmt_res
                                    tool_calls_log.append({"name": "result_formatter", "args": {}})
                            except Exception as fmt_exc:
                                logger.warning("Auto result_formatter failed: %s", fmt_exc)

                tool_content = _compact_tool_result_for_llm(fn_name, result_obj)
                if fn_name == "query_cube" and isinstance(formatted_result, dict):
                    fmt_compact = _compact_tool_result_for_llm("result_formatter", formatted_result, max_chars=1600)
                    tool_content = f"{tool_content}\n[AUTO RESULT_FORMATTER]: {fmt_compact}"

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": tool_content,
                    }
                )

            # After a successful query_cube + auto result_formatter, switch to text-only final call
            if query_result is not None and query_result.get("status") == "success" and not query_result.get("error"):
                final_payload = {
                    "model": groq_model,
                    "messages": messages + [
                        {
                            "role": "user",
                            "content": "Write a clear, concise final answer grounded strictly in the query_cube and result_formatter outputs above.",
                        }
                    ],
                    "temperature": 0.1,
                    "stream": False,
                }
                final_resp = await _call_groq_with_fallback(
                    client,
                    groq_base_url=groq_base_url,
                    groq_api_key=groq_api_key,
                    primary_model=groq_model,
                    payload=final_payload,
                )
                if final_resp.status_code < 400:
                    fdata = final_resp.json()
                    fchoices = fdata.get("choices") or []
                    fmsg = (fchoices[0].get("message") if fchoices else None) or {}
                    ftext = (fmsg.get("content") or "").strip()
                    if ftext:
                        answer_parts.append(ftext)
                break

        if not answer_parts:
            if isinstance(formatted_result, dict) and formatted_result.get("summary"):
                answer_parts.append(str(formatted_result["summary"]))
            elif isinstance(query_result, dict) and query_result.get("rows"):
                rows = query_result["rows"]
                answer_parts.append(
                    f"Retrieved {len(rows)} row(s) from {query_result.get('data_source', 'Cube Core')}."
                )
            elif ontology_contexts:
                last_ont = ontology_contexts[-1]
                if isinstance(last_ont, dict) and last_ont.get("message"):
                    answer_parts.append(str(last_ont["message"]))

    return {
        "tool_calls": tool_calls_log,
        "ontology_contexts": ontology_contexts,
        "cube_metadata": cube_metadata,
        "query_result": query_result,
        "formatted_result": formatted_result,
        "answer_parts": answer_parts,
        "model": groq_model,
    }
