"""Minimal FastAPI server wrapping the existing Google ADK Enterprise Analytics Agent."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.adk.runners import Runner
from google.genai import types
from pydantic import BaseModel, Field

from backend.auth import (
    AuthorizationService,
    LOCAL_DEV_USER_ID,
    OidcConfig,
    OidcTokenVerifier,
    OidcVerificationError,
    SqliteAuthSessionStore,
    generate_pkce_pair,
    generate_state_and_nonce,
    load_auth_config,
    resolve_role_and_plants,
)
from backend.cube import CubeClient, CubeClientError, CubeSchemaValidator, load_cube_config
from backend.ontology import (
    CubeSemanticMapper,
    get_shared_ontology_connector,
    set_shared_ontology_source,
)
from backend.ontology.ontology_config import DEFAULT_ONTOLOGY_PATH
from backend.ontology.ontology_parser import extract_namespaces, parse_ontology
from backend.ontology_library import (
    DEFAULT_ONTOLOGY_ID,
    OntologyActivationError,
    OntologyActivationService,
    OntologyFileStorage,
    OntologyImportResponse,
    OntologyImportService,
    OntologyLibraryListResponse,
    OntologyPreviewResponse,
    OntologyRecord,
    OntologyRegistry,
    OntologyRegistryError,
    OntologyStorageError,
    OntologySyncRequest,
    OntologyValidationError,
    OntologyVersionRecord,
    StudioSyncAuthError,
    StudioSyncConfig,
    StudioSyncVerifier,
    get_max_ontology_upload_bytes,
)
from backend.ontology_library.firebase_sync import sync_ontologies_from_firebase
from backend.security import (
    ApiSecurityMiddleware,
    RateLimitConfig,
    SECURITY_HEADERS,
    SecurityAuditLogger,
    SlidingWindowRateLimiter,
    get_correlation_id,
    load_rate_limit_config,
    resolve_client_ip,
    sanitize_correlation_id,
)
from enterprise_analytics_agent.agent import root_agent
from enterprise_analytics_agent.groq_runner import run_groq_analytics_turn
from enterprise_analytics_agent.ollama_fallback import (
    get_last_llm_provider,
    reset_last_llm_provider,
    restore_last_llm_provider,
)
from enterprise_analytics_agent.tools import (
    _get_active_ontology_info,
    reset_backend_user_claims,
    reset_backend_user_id,
    set_backend_user_claims,
    set_backend_user_id,
)

from .session_store import (
    SessionPersistenceError,
    SqliteAnalyticalContextStore,
    SqliteSessionService,
    load_session_config,
)

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(_PROJECT_ROOT / ".env")

APP_NAME = "enterprise_analytics_agent"
AUTH_COOKIE_NAME = "eai_auth_session"


def _sanitize_redirect_path(raw_path: str | None) -> str:
    """Allow only safe relative redirect paths to prevent open redirects."""
    if not raw_path or not isinstance(raw_path, str):
        return "/"
    trimmed = raw_path.strip()
    if not trimmed.startswith("/") or trimmed.startswith("//"):
        return "/"
    return trimmed


class ChatRequest(BaseModel):
    """Request payload for natural-language agent queries."""

    message: str = Field(..., min_length=1, max_length=16000, description="User natural-language question.")
    session_id: str | None = Field(
        default=None,
        max_length=128,
        description="Optional session ID for multi-turn conversation continuity.",
    )
    user_id: str = Field(default="default_user", max_length=128, description="Caller user identifier (ignored by backend).")


class ChatResponse(BaseModel):
    """Structured response separating agent answer, ontology facts, Cube mappings, and synthetic results."""

    session_id: str
    user_id: str
    question: str
    answer: str
    tool_calls: list[dict[str, Any]]
    ontology_context: dict[str, Any] | None = None
    cube_metadata: dict[str, Any] | None = None
    query_result: dict[str, Any] | None = None
    formatted_result: dict[str, Any] | None = None
    data_sources: list[str]
    cube_schema_validation_status: str = "pending"
    evidence: dict[str, Any] | None = None
    analytical_context: dict[str, Any] | None = None
    follow_up_suggestions: list[str] = Field(default_factory=list)


def _extract_cubes_from_members(members: list[str]) -> list[str]:
    cubes: list[str] = []
    for m in members:
        if isinstance(m, str) and "." in m:
            c = m.split(".", 1)[0]
            if c not in cubes:
                cubes.append(c)
    return cubes


def _build_evidence(
    query_result: dict[str, Any] | None,
    cube_metadata: dict[str, Any] | None,
    merged_ontology: dict[str, Any] | None,
    resolved_schema_status: str,
    formatted_result: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build structured execution and ontology evidence strictly from actual tool outputs."""
    if query_result is None and cube_metadata is None and merged_ontology is None:
        return None

    q = (query_result or {}).get("query") or {}
    measures = list(q.get("measures") or [])
    dimensions = list(q.get("dimensions") or [])
    filters = list(q.get("filters") or [])
    segments = list(q.get("segments") or [])
    time_dim = q.get("time_dimension")
    granularity = q.get("granularity")

    all_members = measures + dimensions + segments + ([time_dim] if time_dim else [])
    cubes = _extract_cubes_from_members(all_members)

    if query_result is not None:
        cube_execution_status = "executed" if query_result.get("status") == "success" else "failed"
    elif cube_metadata is not None:
        if cube_metadata.get("error_code") == "CUBE_CORE_UNAVAILABLE" or cube_metadata.get("valid") is False:
            cube_execution_status = "failed"
        else:
            cube_execution_status = "metadata_only"
    else:
        cube_execution_status = "not_invoked"

    if merged_ontology is not None:
        ontology_tool_status = merged_ontology.get("tool_execution_status") or (
            "executed" if merged_ontology.get("found") else "no_matches"
        )
        runtime_ont = {
            "ontology_id": merged_ontology.get("active_ontology_id"),
            "ontology_name": merged_ontology.get("active_ontology_name"),
            "ontology_version": merged_ontology.get("active_ontology_version"),
            "validation_status": merged_ontology.get("ontology_validation_status"),
        }
    else:
        ontology_tool_status = "not_invoked"
        runtime_ont = _get_active_ontology_info()

    trace_obj = (merged_ontology or {}).get("cross_domain_trace") or {}
    sparql_trace_count = trace_obj.get("sparql_trace_count", 0)
    graph_trace_edges = (trace_obj.get("graph_trace") or {}).get("edge_count", 0)

    evidence: dict[str, Any] = {
        "cube_execution_status": cube_execution_status,
        "ontology_tool_status": ontology_tool_status,
        "cubes": cubes,
        "measures": measures,
        "dimensions": dimensions,
        "filters": filters,
        "segments": segments,
        "time_dimension": time_dim,
        "granularity": granularity,
        "row_count": (query_result or {}).get("row_count", 0) if query_result else 0,
        "data_source": (query_result or {}).get("data_source") if query_result else None,
        "metadata_backend": (cube_metadata or {}).get("execution_backend") if cube_metadata else None,
        "requested_cube_members": (cube_metadata or {}).get("requested") if cube_metadata else None,
        "validation_status": resolved_schema_status,
        "measure_grain": (formatted_result or {}).get("measure_grain", {}),
        "grand_total_safe": (formatted_result or {}).get("grand_total_safe", {}),
        "grand_totals": (formatted_result or {}).get("grand_totals", {}),
        "metric_definitions": (formatted_result or {}).get("metric_definitions", {}),
        "aggregation_warnings": (formatted_result or {}).get("aggregation_warnings", []),
        "calculated_defect_ratios": (formatted_result or {}).get("calculated_defect_ratios", []),
        "raw_rows": ((query_result or {}).get("rows") or [])[:12],
        "active_ontology_id": runtime_ont.get("ontology_id"),
        "active_ontology_name": runtime_ont.get("ontology_name"),
        "active_ontology_version": runtime_ont.get("ontology_version"),
        "ontology_validation_status": runtime_ont.get("validation_status"),
        "matching_method": (merged_ontology or {}).get("matching_method"),
        "top_match_type": (merged_ontology or {}).get("top_match_type"),
        "total_matches_available": (merged_ontology or {}).get("total_matches_available", 0),
        "displayed_matches_count": (merged_ontology or {}).get("match_count", 0),
        "results_truncated": (merged_ontology or {}).get("results_truncated", False),
        "ontology_concepts": [
            m.get("name") for m in (merged_ontology or {}).get("matches", [])[:8] if m.get("name")
        ],
        "retrieval_result_count": (
            (merged_ontology or {}).get("retrieval_result_count", 0) if merged_ontology is not None else 0
        ),
        "tool_execution_status": ontology_tool_status,
        "sparql_queries_executed": (merged_ontology or {}).get("sparql_queries_executed", []),
        "entity_types": (merged_ontology or {}).get("entity_types", []),
        "object_properties": (merged_ontology or {}).get("object_properties", []),
        "data_properties": (merged_ontology or {}).get("data_properties", []),
        "extracted_entities": (merged_ontology or {}).get("extracted_entities", {}),
        "hypothesis_evidence": (merged_ontology or {}).get("hypothesis_evidence", []),
        "scenario_evidence": (merged_ontology or {}).get("scenario_evidence", []),
        "object_property_triples_count": (merged_ontology or {}).get("object_property_triples_count", 0),
        "data_property_assertions_count": (merged_ontology or {}).get("data_property_assertions_count", 0),
        "total_retrieved_triples": (merged_ontology or {}).get("total_retrieved_triples", 0),
        "displayed_triples_count": (merged_ontology or {}).get("displayed_triples_count", 0),
        "relationship_triples": (merged_ontology or {}).get("relationship_triples", []),
        "ontology_trace_count": sparql_trace_count or graph_trace_edges,
    }
    if query_result and isinstance(query_result.get("authorization"), dict):
        evidence["authorization"] = query_result["authorization"]
    return evidence


def _build_follow_up_suggestions(
    cubes: list[str],
    query_result: dict[str, Any] | None,
) -> list[str]:
    """Generate verified domain-appropriate follow-up suggestions."""
    if not query_result or query_result.get("status") != "success":
        return []

    primary = cubes[0] if cubes else ""
    if primary == "Production":
        return [
            "Now show only Chennai Plant.",
            "Compare Chennai Plant with Pune Plant.",
            "Show critical defects by production batch.",
        ]
    if primary == "Quality":
        return [
            "Trace the AEB manufacturing batch to its warranty claim.",
            "Show total production quantity by plant.",
        ]
    if primary == "Finance":
        return [
            "Show warranty claim costs by product.",
            "Show purchase order quantities by customer.",
        ]
    if primary == "Warranty":
        return [
            "Trace the AEB manufacturing batch to its warranty claim.",
            "Compare production cost and revenue by product.",
        ]
    if primary == "ADASValidation":
        return [
            "Show critical defects by production batch.",
            "Show the available ADAS products.",
        ]
    if primary == "Sales":
        return ["Compare production cost and revenue by product."]
    if primary == "Supplier":
        return ["Which supplier provides Front Camera?"]
    return []


class _AnalyticalContextProxy:
    """Dict-like read view backed directly by SqliteAnalyticalContextStore."""

    def __init__(self, store: SqliteAnalyticalContextStore) -> None:
        self._store = store

    def __getitem__(self, key: tuple[str, str]) -> dict[str, Any]:
        uid, sid = key
        val = self._store.get(uid, sid)
        if val is None:
            raise KeyError(key)
        return val

    def get(self, key: tuple[str, str], default: Any = None) -> Any:
        uid, sid = key
        val = self._store.get(uid, sid)
        return val if val is not None else default


def _create_runner(
    session_service: SqliteSessionService,
) -> Runner:
    return Runner(
        app_name=APP_NAME,
        agent=root_agent,
        session_service=session_service,
        auto_create_session=True,
    )


def create_app(
    session_db_path: str | Path | None = None,
    session_ttl_seconds: int | None = None,
    auth_config: OidcConfig | None = None,
    oidc_verifier: OidcTokenVerifier | None = None,
    rate_limit_config: RateLimitConfig | None = None,
    ontology_storage_dir: str | Path | None = None,
    ontology_sync_config: StudioSyncConfig | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    auth_cfg = auth_config or load_auth_config()
    rate_cfg = rate_limit_config or load_rate_limit_config()
    audit_logger = SecurityAuditLogger()
    rate_limiter = SlidingWindowRateLimiter(max_buckets=rate_cfg.max_rate_limit_buckets)
    max_ontology_bytes = get_max_ontology_upload_bytes()

    api = FastAPI(
        title="Enterprise AI Analytics API",
        version="0.1.0",
        description="FastAPI bridge for the Google ADK agent and RDFLib/SPARQL ontology layer.",
    )
    api.state.rate_limit_config = rate_cfg
    api.state.rate_limiter = rate_limiter
    api.state.audit_logger = audit_logger

    # Innermost security middleware runs inside CORS so even 413/429/500 responses receive CORS headers.
    api.add_middleware(
        ApiSecurityMiddleware,
        max_body_bytes=rate_cfg.max_request_body_bytes,
        path_max_body_bytes={
            "/api/ontologies/import": max_ontology_bytes,
            "/api/ontologies/sync": max_ontology_bytes,
        },
        audit_logger=audit_logger,
    )
    api.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "X-Request-ID"],
    )

    @api.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        corr_id = (
            get_correlation_id()
            or getattr(request.state, "correlation_id", "")
            or sanitize_correlation_id(request.headers.get("x-request-id"))
        )
        client_ip = resolve_client_ip(request, rate_cfg)
        audit_logger.emit(
            category="application",
            event_type="app.unhandled_error",
            outcome="error",
            client_ip=client_ip,
            correlation_id=corr_id,
            details={"path": request.url.path, "error_type": type(exc).__name__},
        )
        resp_headers = {"X-Request-ID": corr_id}
        for hk, hv in SECURITY_HEADERS.items():
            resp_headers[hk] = hv
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error.", "correlation_id": corr_id},
            headers=resp_headers,
        )

    session_cfg = load_session_config(
        db_path_override=session_db_path,
        ttl_override=session_ttl_seconds,
    )
    api.state.auth_config = auth_cfg
    api.state.oidc_verifier = oidc_verifier or (
        OidcTokenVerifier(auth_cfg) if auth_cfg.auth_mode == "oidc" else None
    )
    api.state.session_locks = {}
    api.state.session_locks_guard = asyncio.Lock()

    try:
        session_service = SqliteSessionService(config=session_cfg)
        session_service.cleanup_expired()
        auth_session_store = SqliteAuthSessionStore(db=session_service.db)
        auth_session_store.cleanup_expired()
        context_store = SqliteAnalyticalContextStore(
            config=session_cfg, db=session_service.db
        )
        ontology_registry = OntologyRegistry(db=session_service.db)
        ontology_storage = OntologyFileStorage(base_dir=ontology_storage_dir)
        ontology_import_service = OntologyImportService(
            registry=ontology_registry,
            storage=ontology_storage,
        )
        ontology_activation_service = OntologyActivationService(
            registry=ontology_registry,
            storage=ontology_storage,
        )
        studio_sync_verifier = StudioSyncVerifier(
            registry=ontology_registry,
            config=ontology_sync_config,
        )
        api.state.session_service = session_service
        api.state.auth_session_store = auth_session_store
        api.state.analytical_context_store = context_store
        api.state.analytical_contexts = _AnalyticalContextProxy(context_store)
        api.state.ontology_registry = ontology_registry
        api.state.ontology_storage = ontology_storage
        api.state.ontology_import_service = ontology_import_service
        api.state.ontology_activation_service = ontology_activation_service
        api.state.studio_sync_verifier = studio_sync_verifier
        api.state.runner = _create_runner(session_service)
        api.state.persistence_error = None
    except SessionPersistenceError as exc:
        logger.error("SQLite session persistence initialization failed: %s", type(exc).__name__)
        api.state.session_service = None
        api.state.auth_session_store = None
        api.state.analytical_context_store = None
        api.state.analytical_contexts = {}
        api.state.ontology_registry = None
        api.state.ontology_storage = None
        api.state.ontology_import_service = None
        api.state.ontology_activation_service = None
        api.state.studio_sync_verifier = None
        api.state.runner = None
        api.state.persistence_error = str(exc)

    # Pre-warm shared read-only ontology resources before serving requests.
    try:
        if (
            "unittest" not in sys.modules
            and api.state.ontology_registry is not None
            and api.state.ontology_activation_service is not None
        ):
            active_rec = api.state.ontology_registry.get_active_ontology()
            if active_rec and not active_rec.get("is_default"):
                api.state.ontology_activation_service.activate(
                    active_rec["ontology_id"],
                    version=int(active_rec["version"]),
                )
        shared_connector = get_shared_ontology_connector()
        api.state.ontology_connector = shared_connector
        api.state.ontology_health = shared_connector.health_check()
        api.state.ontology_metadata = shared_connector.get_ontology_metadata()
        api.state.cube_catalog = CubeSemanticMapper(shared_connector.graph).build_catalog()
        api.state.ontology_error = None
    except Exception as exc:
        api.state.ontology_connector = None
        api.state.ontology_health = None
        api.state.ontology_metadata = None
        api.state.cube_catalog = None
        api.state.ontology_error = f"{type(exc).__name__}: {exc}"

    async def _get_session_lock(uid: str, sid: str) -> asyncio.Lock:
        key = (uid, sid)
        async with api.state.session_locks_guard:
            lock = api.state.session_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                api.state.session_locks[key] = lock
            return lock

    @api.get("/api/health")
    @api.get("/health")
    def health() -> dict[str, Any]:
        """Return backend, cached ontology, persistence, and live Cube health status without exposing secrets."""
        persistence_status: dict[str, Any]
        if api.state.persistence_error is not None or api.state.session_service is None:
            persistence_status = {
                "status": "error",
                "ready": False,
                "backend": "sqlite",
                "ttl_seconds": session_cfg.ttl_seconds,
            }
        else:
            try:
                persistence_status = api.state.session_service.health_check()
            except SessionPersistenceError:
                persistence_status = {
                    "status": "error",
                    "ready": False,
                    "backend": "sqlite",
                    "ttl_seconds": session_cfg.ttl_seconds,
                }

        if api.state.ontology_error is not None or api.state.ontology_health is None:
            return {
                "status": "degraded",
                "agent_name": root_agent.name,
                "model": str(root_agent.model),
                "api_key_configured": bool(
                    (
                        os.getenv("GOOGLE_API_KEY", "")
                        and os.getenv("GOOGLE_API_KEY", "") != "your_gemini_api_key_here"
                    )
                    or os.getenv("GROQ_API_KEY", "").strip()
                ),
                "ontology": {"status": "error", "error": api.state.ontology_error},
                "persistence": persistence_status,
                "cube_execution_mode": load_cube_config().execution_mode,
                "cube_connectivity": "unavailable",
                "live_cube_configured": load_cube_config().is_live_configured,
                "cube_schema_validation_status": "error",
                "execution_backend": "unavailable",
            }

        ont_health = api.state.ontology_health
        api_key = os.getenv("GOOGLE_API_KEY", "")
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        cube_cfg = load_cube_config()

        cube_connectivity = "synthetic_fallback"
        cube_schema_status = "pending"
        if cube_cfg.execution_mode == "live":
            cube_client = CubeClient(cube_cfg)
            try:
                cube_client.readyz()
                live_meta = cube_client.get_meta(user_id="default_user")
                ont_cat = api.state.cube_catalog
                rec = CubeSchemaValidator.reconcile_with_ontology(ont_cat, live_meta)
                cube_connectivity = "connected"
                cube_schema_status = rec["cube_schema_validation_status"]
            except CubeClientError:
                cube_connectivity = "unavailable"
                cube_schema_status = "error"

        overall_status = "ok" if persistence_status.get("ready") else "degraded"
        return {
            "status": overall_status,
            "agent_name": root_agent.name,
            "model": str(root_agent.model),
            "api_key_configured": bool(
                (api_key and api_key != "your_gemini_api_key_here") or groq_key
            ),
            "ontology": ont_health,
            "persistence": persistence_status,
            "auth": {
                "mode": auth_cfg.auth_mode,
                "oidc_configured": auth_cfg.is_oidc_configured,
            },
            "cube_execution_mode": cube_cfg.execution_mode,
            "cube_connectivity": cube_connectivity,
            "live_cube_configured": cube_cfg.is_live_configured,
            "cube_schema_validation_status": cube_schema_status,
            "execution_backend": "synthetic_cube_core" if cube_cfg.execution_mode == "synthetic" else "live_cube_core",
        }

    def _enforce_rate_limit(
        *,
        bucket_key: str,
        limit: int,
        window_seconds: int,
        client_ip: str,
        user_id: str | None = None,
        scope_label: str,
        path: str,
    ) -> None:
        allowed, retry_after = rate_limiter.allow(
            key=bucket_key,
            limit=limit,
            window_seconds=window_seconds,
        )
        if not allowed:
            audit_logger.emit(
                category="rate_limit",
                event_type="rate_limit.exceeded",
                outcome="blocked",
                user_id=user_id,
                client_ip=client_ip,
                details={"scope": scope_label, "path": path, "retry_after_seconds": retry_after},
            )
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded. Please retry shortly.",
                headers={"Retry-After": str(retry_after)},
            )

    async def _resolve_request_identity(
        request: Request,
        require_csrf: bool = False,
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        """Resolve backend-verified user_id and server-side claims; never trust frontend user_id."""
        if auth_cfg.auth_mode == "disabled":
            return LOCAL_DEV_USER_ID, None, None

        client_ip = resolve_client_ip(request, rate_cfg)
        if api.state.auth_session_store is None or api.state.oidc_verifier is None:
            raise HTTPException(status_code=503, detail="Authentication service is unavailable.")

        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            try:
                claims = await asyncio.to_thread(api.state.oidc_verifier.verify_access_token, token)
            except OidcVerificationError as exc:
                audit_logger.emit(
                    category="authentication",
                    event_type="auth.token_rejected",
                    outcome="denied",
                    client_ip=client_ip,
                    details={"method": "bearer", "path": request.url.path},
                )
                raise HTTPException(status_code=401, detail="Invalid or expired bearer token.") from exc
            role, plant_ids = resolve_role_and_plants(claims, auth_cfg)
            return str(claims["sub"]), {"role": role, "plant_ids": plant_ids}, None

        cookie_sid = request.cookies.get(AUTH_COOKIE_NAME)
        if not cookie_sid:
            audit_logger.emit(
                category="authentication",
                event_type="auth.missing_credentials",
                outcome="denied",
                client_ip=client_ip,
                details={"path": request.url.path},
            )
            raise HTTPException(status_code=401, detail="Authentication required.")

        try:
            auth_sess = await api.state.auth_session_store.aget_auth_session(cookie_sid)
        except SessionPersistenceError as exc:
            raise HTTPException(status_code=503, detail="Session persistence is unavailable.") from exc

        if auth_sess is None:
            audit_logger.emit(
                category="authentication",
                event_type="auth.session_invalid",
                outcome="denied",
                client_ip=client_ip,
                details={"path": request.url.path},
            )
            raise HTTPException(status_code=401, detail="Authentication session expired or revoked.")

        if require_csrf:
            provided_csrf = request.headers.get("x-csrf-token")
            if not api.state.auth_session_store.verify_csrf(auth_sess, provided_csrf):
                audit_logger.emit(
                    category="authentication",
                    event_type="auth.csrf_failed",
                    outcome="denied",
                    user_id=auth_sess["user_id"],
                    client_ip=client_ip,
                    details={"path": request.url.path},
                )
                raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")

        return (
            auth_sess["user_id"],
            {"role": auth_sess["role"], "plant_ids": list(auth_sess["plant_ids"])},
            auth_sess,
        )

    @api.get("/api/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        """Return current authentication state without exposing tokens or secrets."""
        if auth_cfg.auth_mode == "disabled":
            return {
                "auth_mode": "disabled",
                "authenticated": True,
                "user": {
                    "user_id": LOCAL_DEV_USER_ID,
                    "display_name": "Local Development User",
                    "role": "analyst",
                    "authorized_plant_count": 3,
                },
                "csrf_token": None,
            }

        if api.state.auth_session_store is None:
            raise HTTPException(status_code=503, detail="Authentication service is unavailable.")

        cookie_sid = request.cookies.get(AUTH_COOKIE_NAME)
        auth_sess = await api.state.auth_session_store.aget_auth_session(cookie_sid) if cookie_sid else None
        if auth_sess is None:
            return {
                "auth_mode": "oidc",
                "authenticated": False,
                "user": None,
                "csrf_token": None,
            }

        return {
            "auth_mode": "oidc",
            "authenticated": True,
            "user": {
                "user_id": auth_sess["user_id"],
                "display_name": auth_sess["display_name"],
                "email": auth_sess["email"],
                "role": auth_sess["role"],
                "authorized_plant_count": len(auth_sess["plant_ids"]),
            },
            "csrf_token": auth_sess["csrf_token"],
        }

    @api.get("/api/auth/login")
    async def auth_login(request: Request, next: str = "/") -> RedirectResponse:
        """Start OIDC Authorization Code Flow with PKCE (S256)."""
        client_ip = resolve_client_ip(request, rate_cfg)
        _enforce_rate_limit(
            bucket_key=f"auth:ip:{client_ip}",
            limit=rate_cfg.auth_rate_limit,
            window_seconds=rate_cfg.auth_rate_window_seconds,
            client_ip=client_ip,
            scope_label="auth_ip",
            path="/api/auth/login",
        )
        if auth_cfg.auth_mode != "oidc":
            raise HTTPException(status_code=400, detail="OIDC authentication is not enabled.")
        if api.state.auth_session_store is None or api.state.oidc_verifier is None:
            raise HTTPException(status_code=503, detail="Authentication service is unavailable.")

        state, nonce = generate_state_and_nonce()
        code_verifier, code_challenge = generate_pkce_pair()
        safe_next = _sanitize_redirect_path(next)

        await api.state.auth_session_store.acreate_auth_state(
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            redirect_after=safe_next,
            ttl_seconds=auth_cfg.state_ttl_seconds,
        )
        auth_url = await asyncio.to_thread(
            api.state.oidc_verifier.build_authorization_url,
            state,
            nonce,
            code_challenge,
        )
        audit_logger.emit(
            category="authentication",
            event_type="auth.login_started",
            outcome="success",
            client_ip=client_ip,
            details={"redirect_after": safe_next},
        )
        return RedirectResponse(url=auth_url, status_code=302)

    @api.get("/api/auth/callback")
    async def auth_callback(request: Request, code: str = "", state: str = "") -> RedirectResponse:
        """Complete OIDC Authorization Code + PKCE callback and mint HttpOnly auth session cookie."""
        client_ip = resolve_client_ip(request, rate_cfg)
        _enforce_rate_limit(
            bucket_key=f"auth:ip:{client_ip}",
            limit=rate_cfg.auth_rate_limit,
            window_seconds=rate_cfg.auth_rate_window_seconds,
            client_ip=client_ip,
            scope_label="auth_ip",
            path="/api/auth/callback",
        )
        if auth_cfg.auth_mode != "oidc":
            raise HTTPException(status_code=400, detail="OIDC authentication is not enabled.")
        if api.state.auth_session_store is None or api.state.oidc_verifier is None:
            raise HTTPException(status_code=503, detail="Authentication service is unavailable.")
        if not code or not state:
            audit_logger.emit(
                category="authentication",
                event_type="auth.login_failed",
                outcome="denied",
                client_ip=client_ip,
                details={"reason": "missing_code_or_state"},
            )
            raise HTTPException(status_code=400, detail="Missing OIDC authorization code or state.")

        state_rec = await api.state.auth_session_store.aconsume_auth_state(state)
        if state_rec is None:
            audit_logger.emit(
                category="authentication",
                event_type="auth.login_failed",
                outcome="denied",
                client_ip=client_ip,
                details={"reason": "invalid_or_reused_state"},
            )
            raise HTTPException(status_code=400, detail="Invalid, expired, or already-used OIDC state.")

        try:
            tokens = await asyncio.to_thread(
                api.state.oidc_verifier.exchange_code_for_tokens,
                code,
                state_rec["code_verifier"],
            )
            id_claims = await asyncio.to_thread(
                api.state.oidc_verifier.verify_id_token,
                tokens["id_token"],
                state_rec["nonce"],
            )
        except OidcVerificationError as exc:
            audit_logger.emit(
                category="authentication",
                event_type="auth.login_failed",
                outcome="denied",
                client_ip=client_ip,
                details={"reason": "oidc_verification_failed"},
            )
            raise HTTPException(status_code=401, detail="OIDC verification failed.") from exc

        role, plant_ids = resolve_role_and_plants(id_claims, auth_cfg)
        user_id = str(id_claims["sub"])
        display_name = str(id_claims.get("name") or id_claims.get("preferred_username") or user_id)
        email = str(id_claims.get("email") or "")

        auth_sess = await api.state.auth_session_store.acreate_auth_session(
            user_id=user_id,
            display_name=display_name,
            email=email,
            role=role,
            plant_ids=plant_ids,
            ttl_seconds=auth_cfg.session_ttl_seconds,
        )
        audit_logger.emit(
            category="authentication",
            event_type="auth.login_success",
            outcome="success",
            user_id=user_id,
            client_ip=client_ip,
            details={"role": role, "authorized_plant_count": len(plant_ids)},
        )
        response = RedirectResponse(url=_sanitize_redirect_path(state_rec["redirect_after"]), status_code=302)
        response.set_cookie(
            key=AUTH_COOKIE_NAME,
            value=auth_sess["auth_session_id"],
            httponly=True,
            samesite="lax",
            secure=auth_cfg.cookie_secure,
            max_age=auth_cfg.session_ttl_seconds,
            path="/",
        )
        return response

    @api.post("/api/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, str]:
        """Revoke the active backend auth session and clear the HttpOnly cookie."""
        client_ip = resolve_client_ip(request, rate_cfg)
        _enforce_rate_limit(
            bucket_key=f"auth:ip:{client_ip}",
            limit=rate_cfg.auth_rate_limit,
            window_seconds=rate_cfg.auth_rate_window_seconds,
            client_ip=client_ip,
            scope_label="auth_ip",
            path="/api/auth/logout",
        )
        logged_out_user: str | None = None
        if auth_cfg.auth_mode == "oidc" and api.state.auth_session_store is not None:
            cookie_sid = request.cookies.get(AUTH_COOKIE_NAME)
            if cookie_sid:
                auth_sess = await api.state.auth_session_store.aget_auth_session(cookie_sid)
                if auth_sess is not None:
                    provided_csrf = request.headers.get("x-csrf-token")
                    if not api.state.auth_session_store.verify_csrf(auth_sess, provided_csrf):
                        audit_logger.emit(
                            category="authentication",
                            event_type="auth.csrf_failed",
                            outcome="denied",
                            user_id=auth_sess["user_id"],
                            client_ip=client_ip,
                            details={"path": "/api/auth/logout"},
                        )
                        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")
                    logged_out_user = auth_sess["user_id"]
                    await api.state.auth_session_store.arevoke_auth_session(cookie_sid)
        audit_logger.emit(
            category="authentication",
            event_type="auth.logout",
            outcome="success",
            user_id=logged_out_user,
            client_ip=client_ip,
        )
        response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
        return {"status": "logged_out"}

    @api.get("/api/ontology/summary")
    def ontology_summary() -> dict[str, Any]:
        """Return pre-warmed read-only ontology metadata and Cube semantic catalog."""
        if api.state.ontology_error is not None or api.state.ontology_metadata is None:
            raise HTTPException(
                status_code=503,
                detail=f"Ontology resources unavailable: {api.state.ontology_error}",
            )
        return {
            "metadata": api.state.ontology_metadata,
            "health": api.state.ontology_health,
            "cube_catalog": api.state.cube_catalog,
        }

    def _require_ontology_manager(user_id: str, verified_claims: dict[str, Any] | None) -> str:
        role, _ = AuthorizationService().resolve_principal(user_id=user_id, verified_claims=verified_claims)
        if role not in {"administrator", "analyst"}:
            raise HTTPException(
                status_code=403,
                detail="Role is not authorized to modify or activate ontologies.",
            )
        return role

    def _default_ontology_record(is_active: bool) -> dict[str, Any]:
        ont_meta = api.state.ontology_metadata or {}
        ont_health = api.state.ontology_health or {}
        cube_cat = api.state.cube_catalog or {}
        return {
            "ontology_id": DEFAULT_ONTOLOGY_ID,
            "ontology_name": ont_meta.get("label") or "Automotive Enterprise Intelligence Ontology",
            "ontology_iri": ont_meta.get("ontology_iri") or "",
            "description": ont_meta.get("comment") or "Default locally exported automotive ontology.",
            "source_type": "default",
            "source_project_id": None,
            "original_filename": DEFAULT_ONTOLOGY_PATH.name,
            "original_format": ont_meta.get("detected_format") or "turtle",
            "version": 1,
            "checksum_sha256": "default-automotive",
            "imported_at": "",
            "updated_at": "",
            "triple_count": int(ont_health.get("triple_count") or 0),
            "class_count": int(ont_health.get("class_count") or 0),
            "individual_count": int(ont_health.get("individual_count") or 0),
            "object_property_count": int(ont_health.get("object_property_count") or 0),
            "datatype_property_count": int(ont_health.get("data_property_count") or 0),
            "validation_status": "valid" if ont_health.get("status") == "ok" else "error",
            "sync_status": "default",
            "is_active": is_active,
            "is_protected": True,
            "cube_compatible": int(cube_cat.get("cube_count") or 0) > 0,
            "cube_compatibility_notes": f"Default ontology with {int(cube_cat.get('cube_count') or 0)} Cube mapping(s).",
            "storage_location": "data/ontology/automotive_enterprise_intelligence.ttl",
        }

    def _refresh_app_ontology_state(file_path: Path | None = None, rdf_format: str | None = None) -> None:
        conn = set_shared_ontology_source(file_path=file_path, rdf_format=rdf_format)
        api.state.ontology_connector = conn
        api.state.ontology_health = conn.health_check()
        api.state.ontology_metadata = conn.get_ontology_metadata()
        api.state.cube_catalog = CubeSemanticMapper(conn.graph).build_catalog()
        api.state.ontology_error = None

    @api.get("/api/ontologies", response_model=OntologyLibraryListResponse)
    async def list_ontologies(request: Request) -> OntologyLibraryListResponse:
        """List the protected default ontology and all imported/synced ontologies."""
        await _resolve_request_identity(request, require_csrf=False)
        if api.state.ontology_registry is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        if api.state.ontology_import_service is not None:
            await sync_ontologies_from_firebase(api.state.ontology_import_service)
        imported = await api.state.ontology_registry.alist_ontologies()
        active_imported = next((o for o in imported if o["is_active"]), None)
        default_rec = _default_ontology_record(is_active=(active_imported is None))
        all_recs = [OntologyRecord(**default_rec)] + [OntologyRecord(**r) for r in imported]
        synced = [r for r in imported if r["source_type"] == "studio_sync"]
        latest_sync_status = synced[0]["sync_status"] if synced else "none"
        latest_sync_at = synced[0]["updated_at"] if synced else None
        return OntologyLibraryListResponse(
            total_ontologies=len(all_recs),
            imported_count=len(imported),
            active_ontology_id=active_imported["ontology_id"] if active_imported else DEFAULT_ONTOLOGY_ID,
            latest_sync_status=latest_sync_status,
            latest_sync_at=latest_sync_at,
            ontologies=all_recs,
        )

    @api.post("/api/ontologies/import", response_model=OntologyImportResponse)
    async def import_ontology_manual(
        request: Request,
        file: UploadFile = File(...),
        ontology_name: str = Form(default=""),
        description: str = Form(default=""),
    ) -> OntologyImportResponse:
        """Manually upload and validate an RDF/OWL/Turtle/JSON-LD ontology file."""
        client_ip = resolve_client_ip(request, rate_cfg)
        _enforce_rate_limit(
            bucket_key=f"api:ip:{client_ip}",
            limit=rate_cfg.ip_api_rate_limit,
            window_seconds=rate_cfg.api_rate_window_seconds,
            client_ip=client_ip,
            scope_label="api_ip",
            path="/api/ontologies/import",
        )
        if api.state.ontology_import_service is None:
            raise HTTPException(status_code=503, detail="Ontology import service is unavailable.")
        user_id, verified_claims, _ = await _resolve_request_identity(request, require_csrf=True)
        _require_ontology_manager(user_id, verified_claims)
        _enforce_rate_limit(
            bucket_key=f"api:user:{user_id}",
            limit=rate_cfg.user_rate_limit,
            window_seconds=rate_cfg.api_rate_window_seconds,
            client_ip=client_ip,
            user_id=user_id,
            scope_label="api_user",
            path="/api/ontologies/import",
        )

        raw_bytes = await file.read()
        try:
            result = await api.state.ontology_import_service.aimport_bytes(
                raw_bytes=raw_bytes,
                filename=file.filename or "ontology.ttl",
                source_type="manual_upload",
                ontology_name=ontology_name or None,
                description=description or None,
                sync_status="manual",
            )
        except OntologyValidationError as exc:
            audit_logger.emit(
                category="validation",
                event_type="ontology.import_rejected",
                outcome="denied",
                user_id=user_id,
                client_ip=client_ip,
                details={"reason": str(exc)},
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except OntologyStorageError as exc:
            raise HTTPException(status_code=500, detail=f"Ontology storage error: {exc}") from exc

        audit_logger.emit(
            category="application",
            event_type="ontology.manual_imported",
            outcome="success",
            user_id=user_id,
            client_ip=client_ip,
            details={"ontology_id": result.ontology_id, "version": result.version, "status": result.status},
        )
        return result

    @api.post("/api/ontologies/sync", response_model=OntologyImportResponse)
    async def sync_ontology_from_studio(request: Request) -> OntologyImportResponse:
        """Receive authenticated, replay-protected synchronization events from Valeo Ontology Studio."""
        client_ip = resolve_client_ip(request, rate_cfg)
        _enforce_rate_limit(
            bucket_key=f"sync:ip:{client_ip}",
            limit=rate_cfg.auth_rate_limit,
            window_seconds=rate_cfg.auth_rate_window_seconds,
            client_ip=client_ip,
            scope_label="sync_ip",
            path="/api/ontologies/sync",
        )
        if api.state.studio_sync_verifier is None or api.state.ontology_import_service is None:
            raise HTTPException(status_code=503, detail="Ontology synchronization service is unavailable.")

        body_bytes = await request.body()
        ts_hdr = request.headers.get("x-sync-timestamp", "")
        nonce_hdr = request.headers.get("x-sync-nonce", "")
        idem_hdr = request.headers.get("x-idempotency-key", "")
        sig_hdr = request.headers.get("x-sync-signature", "")

        try:
            cached = await asyncio.to_thread(
                api.state.studio_sync_verifier.verify_and_check_idempotency,
                method="POST",
                path="/api/ontologies/sync",
                timestamp=ts_hdr,
                nonce=nonce_hdr,
                idempotency_key=idem_hdr,
                signature=sig_hdr,
                body_bytes=body_bytes,
            )
        except StudioSyncAuthError as exc:
            audit_logger.emit(
                category="authentication",
                event_type="ontology.sync_auth_failed",
                outcome="denied",
                client_ip=client_ip,
                details={"error_code": exc.error_code},
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if cached is not None:
            audit_logger.emit(
                category="application",
                event_type="ontology.sync_idempotent_replay",
                outcome="success",
                client_ip=client_ip,
                details={"ontology_id": cached.get("ontology_id"), "version": cached.get("version")},
            )
            return OntologyImportResponse(**cached)

        try:
            sync_payload = OntologySyncRequest.model_validate_json(body_bytes)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid sync payload: {type(exc).__name__}") from exc

        try:
            result = await api.state.ontology_import_service.aimport_bytes(
                raw_bytes=sync_payload.content.encode("utf-8"),
                filename=sync_payload.filename,
                declared_format=sync_payload.format,
                source_type="studio_sync",
                source_project_id=sync_payload.source_project_id,
                ontology_name=sync_payload.ontology_name,
                description=sync_payload.description,
                sync_status="synced",
            )
        except OntologyValidationError as exc:
            audit_logger.emit(
                category="validation",
                event_type="ontology.sync_validation_failed",
                outcome="denied",
                client_ip=client_ip,
                details={"source_project_id": sync_payload.source_project_id, "reason": str(exc)},
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        await asyncio.to_thread(
            api.state.studio_sync_verifier.record_idempotent_response,
            idempotency_key=idem_hdr,
            body_bytes=body_bytes,
            response=result.model_dump(),
        )
        audit_logger.emit(
            category="application",
            event_type="ontology.studio_synced",
            outcome="success",
            client_ip=client_ip,
            details={
                "ontology_id": result.ontology_id,
                "version": result.version,
                "status": result.status,
            },
        )
        return result

    @api.get("/api/ontologies/active")
    async def get_active_ontology_status(request: Request) -> dict[str, Any]:
        """Return metadata and compatibility status for the currently active ontology."""
        await _resolve_request_identity(request, require_csrf=False)
        if api.state.ontology_activation_service is None:
            raise HTTPException(status_code=503, detail="Ontology activation service is unavailable.")
        return await api.state.ontology_activation_service.aget_active_status()

    @api.post("/api/ontologies/deactivate")
    async def deactivate_active_ontology(request: Request) -> dict[str, Any]:
        """Safely roll back to the default automotive enterprise ontology."""
        client_ip = resolve_client_ip(request, rate_cfg)
        user_id, verified_claims, _ = await _resolve_request_identity(request, require_csrf=True)
        _require_ontology_manager(user_id, verified_claims)
        if api.state.ontology_activation_service is None:
            raise HTTPException(status_code=503, detail="Ontology activation service is unavailable.")
        try:
            result = await api.state.ontology_activation_service.adeactivate()
        except OntologyActivationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        conn = get_shared_ontology_connector()
        api.state.ontology_connector = conn
        api.state.ontology_health = conn.health_check()
        api.state.ontology_metadata = conn.get_ontology_metadata()
        api.state.cube_catalog = CubeSemanticMapper(conn.graph).build_catalog()
        api.state.ontology_error = None
        audit_logger.emit(
            category="application",
            event_type="ontology.deactivated",
            outcome="success",
            user_id=user_id,
            client_ip=client_ip,
            details={"active_ontology_id": result["ontology_id"]},
        )
        return result

    @api.get("/api/ontologies/{ontology_id}", response_model=OntologyRecord)
    async def get_ontology_details(ontology_id: str, request: Request) -> OntologyRecord:
        await _resolve_request_identity(request, require_csrf=False)
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            active_imp = await api.state.ontology_registry.aget_active_ontology() if api.state.ontology_registry else None
            return OntologyRecord(**_default_ontology_record(is_active=(active_imp is None)))
        if api.state.ontology_registry is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        rec = await api.state.ontology_registry.aget_ontology(ontology_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Ontology not found.")
        return OntologyRecord(**rec)

    @api.get("/api/ontologies/{ontology_id}/versions", response_model=list[OntologyVersionRecord])
    async def get_ontology_versions(ontology_id: str, request: Request) -> list[OntologyVersionRecord]:
        await _resolve_request_identity(request, require_csrf=False)
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            d = _default_ontology_record(is_active=True)
            return [
                OntologyVersionRecord(
                    ontology_id=d["ontology_id"],
                    version=1,
                    checksum_sha256=d["checksum_sha256"],
                    original_filename=d["original_filename"],
                    original_format=d["original_format"],
                    triple_count=d["triple_count"],
                    class_count=d["class_count"],
                    individual_count=d["individual_count"],
                    object_property_count=d["object_property_count"],
                    datatype_property_count=d["datatype_property_count"],
                    validation_status="valid",
                    cube_compatible=d["cube_compatible"],
                    cube_compatibility_notes=d["cube_compatibility_notes"],
                    storage_location=d["storage_location"],
                    created_at="",
                )
            ]
        if api.state.ontology_registry is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        rec = await api.state.ontology_registry.aget_ontology(ontology_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Ontology not found.")
        versions = await api.state.ontology_registry.alist_versions(ontology_id)
        return [OntologyVersionRecord(**v) for v in versions]

    @api.get("/api/ontologies/{ontology_id}/preview", response_model=OntologyPreviewResponse)
    async def preview_ontology(ontology_id: str, request: Request) -> OntologyPreviewResponse:
        await _resolve_request_identity(request, require_csrf=False)
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            conn = get_shared_ontology_connector()
            if str(conn.loaded.source_path) != str(DEFAULT_ONTOLOGY_PATH):
                from backend.ontology.ontology_loader import load_ontology

                loaded = await asyncio.to_thread(load_ontology, DEFAULT_ONTOLOGY_PATH, "turtle")
                g = loaded.graph
            else:
                g = conn.graph
            parsed = await asyncio.to_thread(parse_ontology, g)
            ns = await asyncio.to_thread(extract_namespaces, g)
            d = _default_ontology_record(is_active=True)
            return OntologyPreviewResponse(
                ontology_id=DEFAULT_ONTOLOGY_ID,
                ontology_name=d["ontology_name"],
                ontology_iri=d["ontology_iri"],
                version=1,
                detected_format=d["original_format"],
                triple_count=d["triple_count"],
                class_count=len(parsed.classes),
                individual_count=len(parsed.individuals),
                object_property_count=len(parsed.object_properties),
                datatype_property_count=len(parsed.data_properties),
                cube_compatible=d["cube_compatible"],
                cube_compatibility_notes=d["cube_compatibility_notes"],
                namespaces=ns,
                classes=parsed.classes,
                individuals=parsed.individuals,
                object_properties=parsed.object_properties,
                datatype_properties=parsed.data_properties,
                relationships=parsed.relationships[:100],
            )

        if api.state.ontology_registry is None or api.state.ontology_storage is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        rec = await api.state.ontology_registry.aget_ontology(ontology_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Ontology not found.")
        norm_path = api.state.ontology_storage.get_normalized_file_path(ontology_id, rec["version"])
        from backend.ontology.ontology_loader import load_ontology

        loaded = await asyncio.to_thread(load_ontology, norm_path, "turtle")
        parsed = await asyncio.to_thread(parse_ontology, loaded.graph)
        ns = await asyncio.to_thread(extract_namespaces, loaded.graph)
        return OntologyPreviewResponse(
            ontology_id=rec["ontology_id"],
            ontology_name=rec["ontology_name"],
            ontology_iri=rec["ontology_iri"],
            version=rec["version"],
            detected_format=rec["original_format"],
            triple_count=rec["triple_count"],
            class_count=len(parsed.classes),
            individual_count=len(parsed.individuals),
            object_property_count=len(parsed.object_properties),
            datatype_property_count=len(parsed.data_properties),
            cube_compatible=rec["cube_compatible"],
            cube_compatibility_notes=rec["cube_compatibility_notes"],
            namespaces=ns,
            classes=parsed.classes,
            individuals=parsed.individuals,
            object_properties=parsed.object_properties,
            datatype_properties=parsed.data_properties,
            relationships=parsed.relationships[:100],
        )

    @api.get("/api/ontologies/{ontology_id}/download")
    async def download_ontology(ontology_id: str, request: Request) -> FileResponse:
        await _resolve_request_identity(request, require_csrf=False)
        if ontology_id == DEFAULT_ONTOLOGY_ID:
            return FileResponse(
                path=str(DEFAULT_ONTOLOGY_PATH),
                filename=DEFAULT_ONTOLOGY_PATH.name,
                media_type="text/turtle",
            )
        if api.state.ontology_registry is None or api.state.ontology_storage is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        rec = await api.state.ontology_registry.aget_ontology(ontology_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Ontology not found.")
        ext = Path(rec["original_filename"]).suffix.lower() or ".ttl"
        file_path = api.state.ontology_storage.get_original_file_path(ontology_id, rec["version"], ext)
        return FileResponse(
            path=str(file_path),
            filename=rec["original_filename"],
            media_type="application/octet-stream",
        )

    @api.get("/api/ontologies/{ontology_id}/activation-check")
    async def check_ontology_activation(
        ontology_id: str,
        request: Request,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Validate RDF parsing and Cube compatibility before user confirms activation."""
        await _resolve_request_identity(request, require_csrf=False)
        if api.state.ontology_activation_service is None:
            raise HTTPException(status_code=503, detail="Ontology activation service is unavailable.")
        try:
            return await api.state.ontology_activation_service.acheck_activation(
                ontology_id, version=version
            )
        except OntologyActivationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @api.post("/api/ontologies/{ontology_id}/activate")
    async def activate_ontology(
        ontology_id: str,
        request: Request,
        version: int | None = None,
    ) -> dict[str, Any]:
        client_ip = resolve_client_ip(request, rate_cfg)
        user_id, verified_claims, _ = await _resolve_request_identity(request, require_csrf=True)
        _require_ontology_manager(user_id, verified_claims)
        if api.state.ontology_activation_service is None:
            raise HTTPException(status_code=503, detail="Ontology activation service is unavailable.")
        try:
            result = await api.state.ontology_activation_service.aactivate(
                ontology_id, version=version
            )
        except OntologyActivationError as exc:
            audit_logger.emit(
                category="validation",
                event_type="ontology.activation_failed",
                outcome="denied",
                user_id=user_id,
                client_ip=client_ip,
                details={"ontology_id": ontology_id, "reason": str(exc)},
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        conn = get_shared_ontology_connector()
        api.state.ontology_connector = conn
        api.state.ontology_health = conn.health_check()
        api.state.ontology_metadata = conn.get_ontology_metadata()
        api.state.cube_catalog = CubeSemanticMapper(conn.graph).build_catalog()
        api.state.ontology_error = None
        audit_logger.emit(
            category="application",
            event_type="ontology.activated",
            outcome="success",
            user_id=user_id,
            client_ip=client_ip,
            details={"ontology_id": result["ontology_id"], "version": result["version"]},
        )
        return result

    @api.post("/api/ontologies/{ontology_id}/deactivate")
    async def deactivate_ontology(ontology_id: str, request: Request) -> dict[str, Any]:
        return await deactivate_active_ontology(request)

    @api.delete("/api/ontologies/{ontology_id}")
    async def delete_ontology(ontology_id: str, request: Request) -> dict[str, Any]:
        user_id, verified_claims, _ = await _resolve_request_identity(request, require_csrf=True)
        _require_ontology_manager(user_id, verified_claims)
        if api.state.ontology_registry is None or api.state.ontology_storage is None:
            raise HTTPException(status_code=503, detail="Ontology registry is unavailable.")
        try:
            deleted = await api.state.ontology_registry.adelete_ontology(ontology_id)
        except OntologyRegistryError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        api.state.ontology_storage.delete_ontology_files(ontology_id)
        return {"deleted": True, "ontology_id": deleted["ontology_id"]}

    @api.post("/api/chat", response_model=ChatResponse)
    @api.post("/api/query", response_model=ChatResponse)
    async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
        """Execute a natural-language turn against the Google ADK agent."""
        client_ip = resolve_client_ip(request, rate_cfg)
        # Apply IP rate limit BEFORE authentication so unauthenticated floods cannot bypass IP limits.
        _enforce_rate_limit(
            bucket_key=f"api:ip:{client_ip}",
            limit=rate_cfg.ip_api_rate_limit,
            window_seconds=rate_cfg.api_rate_window_seconds,
            client_ip=client_ip,
            scope_label="api_ip",
            path=request.url.path,
        )

        question = payload.message.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Message must not be empty.")

        if api.state.persistence_error is not None or api.state.runner is None:
            raise HTTPException(
                status_code=503,
                detail="Session persistence is unavailable.",
            )

        user_id, verified_claims, _ = await _resolve_request_identity(request, require_csrf=True)
        # Apply per-user rate limit ONLY after backend identity resolution (never from payload.user_id).
        _enforce_rate_limit(
            bucket_key=f"api:user:{user_id}",
            limit=rate_cfg.user_rate_limit,
            window_seconds=rate_cfg.api_rate_window_seconds,
            client_ip=client_ip,
            user_id=user_id,
            scope_label="api_user",
            path=request.url.path,
        )
        session_id = payload.session_id or str(uuid.uuid4())
        session_lock = await _get_session_lock(user_id, session_id)

        tool_calls: list[dict[str, Any]] = []
        ontology_contexts: list[dict[str, Any]] = []
        cube_metadata: dict[str, Any] | None = None
        query_result: dict[str, Any] | None = None
        formatted_result: dict[str, Any] | None = None
        answer_parts: list[str] = []

        async with session_lock:
            try:
                prior_ctx = await api.state.analytical_context_store.aget(user_id, session_id)
            except SessionPersistenceError as exc:
                logger.error("Failed reading analytical context: %s", type(exc).__name__)
                raise HTTPException(
                    status_code=503,
                    detail="Session persistence is unavailable.",
                ) from exc

            prompt_text = question
            if prior_ctx:
                prompt_text = (
                    f"[SESSION ANALYTICAL CONTEXT (backend-verified, read-only): "
                    f"last_measures={prior_ctx.get('measures')}, "
                    f"last_dimensions={prior_ctx.get('dimensions')}, "
                    f"last_filters={prior_ctx.get('filters')}, "
                    f"last_segments={prior_ctx.get('segments')}, "
                    f"last_time_dimension={prior_ctx.get('time_dimension')}, "
                    f"last_granularity={prior_ctx.get('granularity')}]\n"
                    f"User question: {question}"
                )

            user_content = types.Content(
                role="user",
                parts=[types.Part.from_text(text=prompt_text)],
            )

            ctx_token = set_backend_user_id(user_id)
            claims_token = set_backend_user_claims(verified_claims)
            llm_token = reset_last_llm_provider()
            chat_timeout = float(os.getenv("CHAT_EXECUTION_TIMEOUT_SECONDS", "90"))
            llm_fallback_source: str | None = None

            async def _execute_agent_turn() -> None:
                nonlocal cube_metadata, query_result, formatted_result
                groq_key_val = os.getenv("GROQ_API_KEY", "").strip()
                llm_prov = os.getenv("LLM_PROVIDER", "auto").strip().lower()
                if (llm_prov == "groq") or (llm_prov in {"", "auto"} and bool(groq_key_val)):
                    groq_res = await run_groq_analytics_turn(
                        prompt_text=prompt_text,
                        history_turns=None,
                    )
                    tool_calls.extend(groq_res.get("tool_calls") or [])
                    ontology_contexts.extend(groq_res.get("ontology_contexts") or [])
                    if groq_res.get("cube_metadata") is not None:
                        cube_metadata = groq_res["cube_metadata"]
                    if groq_res.get("query_result") is not None:
                        query_result = groq_res["query_result"]
                    if groq_res.get("formatted_result") is not None:
                        formatted_result = groq_res["formatted_result"]
                    answer_parts.extend(groq_res.get("answer_parts") or [])
                    return

                async for event in api.state.runner.run_async(
                    user_id=user_id,
                    session_id=session_id,
                    new_message=user_content,
                ):
                    content = getattr(event, "content", None)
                    if not content or not getattr(content, "parts", None):
                        continue
                    for part in content.parts:
                        fn_call = getattr(part, "function_call", None)
                        if fn_call:
                            tool_calls.append(
                                {
                                    "name": fn_call.name,
                                    "args": dict(fn_call.args or {}),
                                }
                            )
                        fn_resp = getattr(part, "function_response", None)
                        if fn_resp:
                            resp_data = dict(fn_resp.response or {})
                            if fn_resp.name == "ontology_lookup":
                                ontology_contexts.append(resp_data)
                            elif fn_resp.name == "cube_metadata_lookup":
                                cube_metadata = resp_data
                            elif fn_resp.name == "query_cube":
                                query_result = resp_data
                            elif fn_resp.name == "result_formatter":
                                formatted_result = resp_data
                        text = getattr(part, "text", None)
                        if text and getattr(event, "author", None) == root_agent.name:
                            # Keep final/assistant text parts
                            if event.is_final_response():
                                answer_parts.append(text)

            try:
                await asyncio.wait_for(_execute_agent_turn(), timeout=chat_timeout)
                llm_fallback_source = get_last_llm_provider()
            except asyncio.TimeoutError as exc:
                logger.warning("ADK agent execution timed out after %.1fs", chat_timeout)
                raise HTTPException(
                    status_code=504,
                    detail="Analytics agent execution timed out. Please narrow your question and retry.",
                ) from exc
            except HTTPException:
                raise
            except SessionPersistenceError as exc:
                logger.error("SQLite session persistence failed during chat: %s", type(exc).__name__)
                raise HTTPException(
                    status_code=503,
                    detail="Session persistence is unavailable.",
                ) from exc
            except Exception as exc:
                exc_name = type(exc).__name__
                logger.exception("Agent execution failed (%s): %s", exc_name, exc)
                if "ResourceExhausted" in exc_name or "429" in str(exc):
                    raise HTTPException(
                        status_code=429,
                        detail="Upstream Gemini API quota or rate limit exceeded. Please retry shortly.",
                    ) from exc
                raise HTTPException(
                    status_code=502,
                    detail=f"ADK agent execution failed: {exc_name}",
                ) from exc
            finally:
                restore_last_llm_provider(llm_token)
                reset_backend_user_claims(claims_token)
                reset_backend_user_id(ctx_token)

        merged_ontology: dict[str, Any] | None = None
        if ontology_contexts:
            # Merge multiple ontology_lookup calls from a single turn if needed
            all_matches: list[dict[str, Any]] = []
            seen_uris: set[str] = set()
            merged_trace: dict[str, Any] | None = None
            sparql_queries: list[str] = []
            entity_types_set: set[str] = set()
            obj_props_set: set[str] = set()
            data_props_set: set[str] = set()
            triples_list: list[str] = []
            seen_triples: set[str] = set()
            data_assertions_seen: set[tuple[str, str, str]] = set()
            merged_entities: dict[str, set[str]] = {
                "ontology_classes": set(),
                "named_individuals": set(),
                "sensors": set(),
                "readings": set(),
                "diagnostic_codes": set(),
                "fault_hypotheses": set(),
                "components": set(),
            }
            merged_hypotheses: list[dict[str, Any]] = []
            seen_hyp_ids: set[str] = set()
            merged_scenarios: list[dict[str, Any]] = []
            seen_scen_ids: set[str] = set()

            for ctx in ontology_contexts:
                for qname in ctx.get("sparql_queries_executed", []):
                    if qname and qname not in sparql_queries:
                        sparql_queries.append(qname)
                ext = ctx.get("extracted_entities") or {}
                for bucket in merged_entities:
                    merged_entities[bucket].update(ext.get(bucket) or [])
                for hyp in ctx.get("hypothesis_evidence") or []:
                    hid = hyp.get("hypothesis_id")
                    if hid and hid not in seen_hyp_ids:
                        seen_hyp_ids.add(hid)
                        merged_hypotheses.append(hyp)
                for scen in ctx.get("scenario_evidence") or []:
                    sid = scen.get("scenario_id")
                    if sid and sid not in seen_scen_ids:
                        seen_scen_ids.add(sid)
                        merged_scenarios.append(scen)
                for m in ctx.get("matches", []):
                    uri = m.get("uri", "")
                    if uri and uri not in seen_uris:
                        seen_uris.add(uri)
                        all_matches.append(m)
                    if m.get("type"):
                        entity_types_set.add(m["type"])
                    m_name = m.get("name", "")
                    for k, v in (m.get("data_properties") or {}).items():
                        data_props_set.add(k)
                        data_assertions_seen.add((m_name, str(k), str(v)))
                    for rel in m.get("relationships", []):
                        pred = str(rel.get("predicate", "")).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                        src = str(rel.get("source", "")).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                        tgt = str(rel.get("target", "")).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                        if pred:
                            obj_props_set.add(pred)
                        triple_str = f"{src} -> {pred} -> {tgt}"
                        if src and pred and tgt and triple_str not in seen_triples:
                            seen_triples.add(triple_str)
                            if len(triples_list) < 25:
                                triples_list.append(triple_str)
                trace_ctx = ctx.get("cross_domain_trace")
                if trace_ctx and merged_trace is None:
                    merged_trace = trace_ctx
                    gt = trace_ctx.get("graph_trace") or {}
                    for node in gt.get("nodes", []):
                        n_name = node.get("name", "")
                        for t in node.get("types", []):
                            entity_types_set.add(t)
                        for k, v in (node.get("data_properties") or {}).items():
                            data_props_set.add(k)
                            data_assertions_seen.add((n_name, str(k), str(v)))
                    for edge in gt.get("edges", []):
                        pred = edge.get("predicate", "")
                        src = edge.get("source_name", "")
                        tgt = edge.get("target_name", "")
                        if pred:
                            obj_props_set.add(pred)
                        triple_str = f"{src} -> {pred} -> {tgt}"
                        if src and pred and tgt and triple_str not in seen_triples:
                            seen_triples.add(triple_str)
                            if len(triples_list) < 25:
                                triples_list.append(triple_str)

            last_ctx = ontology_contexts[-1]
            found_any = any(ctx.get("found") for ctx in ontology_contexts)
            unique_entity_total = len(
                merged_entities["ontology_classes"] | merged_entities["named_individuals"]
            ) or len(all_matches)
            obj_triple_count = len(seen_triples)
            data_assertion_count = len(data_assertions_seen)
            total_retrieved_triples = obj_triple_count + data_assertion_count
            extracted_summary = {
                "unique_entity_count": unique_entity_total,
                **{k: sorted(v) for k, v in merged_entities.items()},
            }

            merged_ontology = {
                "found": found_any,
                "source": last_ctx.get("source", "rdflib_ontology"),
                "active_ontology_id": last_ctx.get("active_ontology_id"),
                "active_ontology_name": last_ctx.get("active_ontology_name"),
                "active_ontology_version": last_ctx.get("active_ontology_version"),
                "ontology_validation_status": last_ctx.get("ontology_validation_status", "valid"),
                "cube_compatible": last_ctx.get("cube_compatible"),
                "cube_schema_validation_status": last_ctx.get(
                    "cube_schema_validation_status", "pending"
                ),
                "matching_method": last_ctx.get("matching_method", "tiered_sparql_resolution"),
                "top_match_type": last_ctx.get("top_match_type", "no_match"),
                "queries": [ctx.get("query") for ctx in ontology_contexts],
                "sparql_queries_executed": sparql_queries,
                "match_count": len(all_matches),
                "total_matches_available": sum(
                    int(ctx.get("total_matches_available", ctx.get("match_count", 0)) or 0)
                    for ctx in ontology_contexts
                )
                or len(all_matches),
                "results_truncated": any(bool(ctx.get("results_truncated")) for ctx in ontology_contexts),
                "retrieval_result_count": unique_entity_total,
                "tool_execution_status": "executed" if found_any else "no_matches",
                "entity_types": sorted(entity_types_set),
                "object_properties": sorted(obj_props_set),
                "data_properties": sorted(data_props_set),
                "extracted_entities": extracted_summary,
                "hypothesis_evidence": merged_hypotheses,
                "scenario_evidence": merged_scenarios,
                "object_property_triples_count": obj_triple_count,
                "data_property_assertions_count": data_assertion_count,
                "total_retrieved_triples": total_retrieved_triples,
                "displayed_triples_count": len(triples_list),
                "relationship_triples": triples_list,
                "matches": all_matches,
                "available_cubes": last_ctx.get("available_cubes", []),
                "cross_domain_trace": merged_trace,
                "message": last_ctx.get("message", ""),
            }

        data_sources: list[str] = []
        if merged_ontology is not None:
            ont_label = merged_ontology.get("active_ontology_name") or "automotive_enterprise_intelligence.ttl"
            data_sources.append(f"rdflib_ontology ({ont_label})")
        if cube_metadata is not None:
            meta_status = cube_metadata.get("cube_schema_validation_status", "pending")
            data_sources.append(f"cube_metadata ({cube_metadata.get('execution_backend', 'unknown')}: {meta_status})")
        if query_result is not None and query_result.get("status") == "success":
            data_sources.append(query_result.get("data_source", "synthetic_cube_core"))
        if llm_fallback_source:
            data_sources.append(llm_fallback_source)

        if query_result is not None and query_result.get("cube_schema_validation_status"):
            resolved_schema_status = query_result["cube_schema_validation_status"]
        elif cube_metadata is not None:
            if cube_metadata.get("error_code") == "CUBE_CORE_UNAVAILABLE":
                resolved_schema_status = "error"
            elif cube_metadata.get("valid") is False:
                resolved_schema_status = "rejected"
            else:
                resolved_schema_status = cube_metadata.get(
                    "cube_schema_validation_status", "pending"
                )
        elif merged_ontology is not None:
            resolved_schema_status = merged_ontology.get(
                "cube_schema_validation_status", "pending"
            )
        else:
            resolved_schema_status = "not_validated"

        evidence = _build_evidence(
            query_result=query_result,
            cube_metadata=cube_metadata,
            merged_ontology=merged_ontology,
            resolved_schema_status=resolved_schema_status,
            formatted_result=formatted_result,
        )
        if query_result and isinstance(query_result.get("authorization"), dict):
            authz_meta = query_result["authorization"]
            audit_logger.emit(
                category="authorization",
                event_type="authz.allowed" if authz_meta.get("decision") == "allowed" else "authz.denied",
                outcome=str(authz_meta.get("decision") or "denied"),
                user_id=user_id,
                client_ip=client_ip,
                details=authz_meta,
            )

        # Update persistent analytical context ONLY on a successful query_cube execution.
        if query_result is not None and query_result.get("status") == "success":
            q_info = query_result.get("query") or {}
            updated_ctx = {
                "measures": list(q_info.get("measures") or []),
                "dimensions": list(q_info.get("dimensions") or []),
                "filters": list(q_info.get("filters") or []),
                "segments": list(q_info.get("segments") or []),
                "time_dimension": q_info.get("time_dimension"),
                "granularity": q_info.get("granularity"),
                "data_source": query_result.get("data_source"),
                "cube_schema_validation_status": resolved_schema_status,
                "row_count": query_result.get("row_count", 0),
            }
            try:
                await api.state.analytical_context_store.aupsert(
                    user_id, session_id, updated_ctx
                )
            except SessionPersistenceError as exc:
                logger.error("Failed persisting analytical context: %s", type(exc).__name__)
                raise HTTPException(
                    status_code=503,
                    detail="Session persistence is unavailable.",
                ) from exc

        try:
            active_ctx = await api.state.analytical_context_store.aget(user_id, session_id)
        except SessionPersistenceError as exc:
            logger.error("Failed reloading analytical context: %s", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail="Session persistence is unavailable.",
            ) from exc

        suggestions = _build_follow_up_suggestions(
            cubes=(evidence or {}).get("cubes", []),
            query_result=query_result,
        )

        return ChatResponse(
            session_id=session_id,
            user_id=user_id,
            question=question,
            answer="\n".join(answer_parts).strip(),
            tool_calls=tool_calls,
            ontology_context=merged_ontology,
            cube_metadata=cube_metadata,
            query_result=query_result,
            formatted_result=formatted_result,
            data_sources=data_sources,
            cube_schema_validation_status=resolved_schema_status,
            evidence=evidence,
            analytical_context=active_ctx,
            follow_up_suggestions=suggestions,
        )

    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend_dist.is_dir():
        assets_dir = frontend_dist / "assets"
        if assets_dir.is_dir():
            api.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend_assets")

        @api.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        async def serve_spa_root() -> FileResponse:
            return FileResponse(frontend_dist / "index.html")

        @api.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        async def serve_spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not found")
            dist_root = frontend_dist.resolve()
            candidate = (dist_root / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(dist_root):
                return FileResponse(candidate)
            return FileResponse(dist_root / "index.html")

    return api


app = create_app()
