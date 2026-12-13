# High-Level Design (HLD) Architecture
## Enterprise AI Analytics (EAA) & Valeo Ontology Studio Integration
### Final Architecture Document — Post-Stage 8.3 Engineering Freeze

> **Proof-of-Concept Disclaimer:** Enterprise AI Analytics (EAA) and its integration with Valeo Ontology Studio represent a personal Proof of Concept (POC) using synthetic automotive data (`automotive_synthetic.duckdb`) and modeled ontology scenarios. It is **not** an officially deployed Valeo production system, and its modeled braking scenarios do not represent validated real-vehicle diagnostic decisions.

---

## 1. Document Control

| Field | Value |
| :--- | :--- |
| **Document Title** | High-Level Design (HLD) Architecture — Enterprise AI Analytics (EAA) & Valeo Ontology Studio Integration |
| **Project Name** | Enterprise AI Analytics (EAA) |
| **Version** | 1.0 (Post-Stage 8.3 Engineering Freeze) |
| **Date** | December 2026 |
| **Prepared For** | Technical Lead, Technical Manager, Solution Architect, Enterprise Architect, Development Team, Technical Review Board |
| **Document Status** | Frozen for Technical Review & Demonstration (Documentation-Only) |
| **Scope** | EAA Platform (`D:\AI Analysis Valeo\Enterprise_AI_Analytics`) and Valeo Ontology Studio (`D:\ontology\valeo-webprotege`) |
| **Intended Audience** | Architecture, Engineering, AI/ML, Security, and Management Stakeholders |

### Revision History

| Version | Date | Author / Role | Summary of Changes |
| :--- | :--- | :--- | :--- |
| `1.0` | December 2026 | Solution & AI Architecture Documentation | Initial frozen HLD baseline reflecting complete implementation through Stage 8.3 (tiered SPARQL retrieval, explicit `indicatesFault`, scenario evidence validation, Studio HMAC sync, and Cube Core analytics). |

---

## 2. Executive Architecture Summary

Enterprise AI Analytics (EAA) is an integrated AI-powered analytics and semantic knowledge platform built as a personal Proof of Concept. It enables engineers and business analysts to ask natural-language questions and receive answers grounded in both **formal RDF/OWL ontologies** and **governed quantitative Cube metrics**, accompanied by full execution evidence in a Semantic Grounding & Results Inspector.

EAA combines three complementary paradigms:
1. **AI Orchestration (`Google ADK 2.11.0` + `Gemini 2.5 Flash`):** Interprets user intent and strictly delegates retrieval to four deterministic tools (`ontology_lookup`, `cube_metadata_lookup`, `query_cube`, `result_formatter`).
2. **Semantic Knowledge Graph (`RDFLib 7.6.0` + `SPARQL 1.1`):** Resolves business terminology, cross-domain relationships, and automotive fault-diagnosis evidence against the active ontology graph.
3. **Quantitative Analytics (`Cube Core 1.8.39` + `DuckDB`):** Executes plant-authorized aggregations and comparisons across eight automotive semantic Cube models.

To support collaborative ontology engineering, **Valeo Ontology Studio** (`React 19`, `TypeScript 5.7`, `Express 4`, `Firebase Realtime Database`) connects to EAA via a server-side **HMAC-SHA256** synchronization pipeline, enabling authored ontologies to be validated, deduplicated, immutably versioned, previewed, and atomically activated in EAA without service restarts.

**Current POC Boundaries:** The system runs locally across four service ports (`4000`, `4001`, `8000`, `5173`) using synthetic DuckDB data and local SQLite persistence. Corporate OIDC enforcement, production TLS, distributed rate limiting, managed persistence, monitoring, and load testing remain production prerequisites.

---

## 3. Business Context and Architecture Drivers

The EAA architecture is shaped by seven Proof-of-Concept design drivers (not claimed as verified operational issues in Valeo's production environment):

1. **Distributed Enterprise Knowledge:** Analytical domains (Manufacturing, Quality, Engineering/ADAS, Finance, Sales, Supply Chain, Warranty) often reside in separate schemas requiring unified semantic linkage.
2. **Semantic Terminology:** Natural-language queries require formal definitions (`owl:Class`, `rdfs:label`, `skos:altLabel`) to map business terms to exact analytical members.
3. **Quantitative Analytics:** Aggregations, trends, and plant-level filtering require a governed OLAP semantic layer (`Cube Core`) rather than raw LLM-generated SQL.
4. **Ontology-Based Relationships:** Multi-hop component, sensor, diagnostic-code, and fault-hypothesis relationships are naturally expressed as RDF/OWL triples rather than flat tables.
5. **Evidence-Grounded AI:** AI responses must cite retrieved RDF triples, SPARQL queries, and Cube metadata—and disclose missing evidence rather than fabricating root causes.
6. **Automotive Diagnostic Traceability:** Investigating modeled braking anomalies requires traversing `Brake_Pedal` -> `Sensor` -> `Sensor_Reading` -> `Diagnostic_Code` -> `Fault_Hypothesis` -> `requiresInspection`.
7. **Governed Ontology Lifecycle:** Ontologies authored in Studio must enter EAA through authenticated sync, SHA-256 deduplication, immutable versioning, and explicit activation with safe default rollback.

---

## 4. System Context Diagram

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/01_system_context_diagram.png` (Editable source: `01_system_context_diagram.mmd`)

The C4 System Context illustrates the actual implemented actors and external systems:
- **Engineer / Analyst / Author:** Interacts with EAA (`http://127.0.0.1:5173` -> FastAPI `:8000`) for natural-language analytics and ontology management, and with Valeo Ontology Studio (`:5173` -> Express `:4001`) for collaborative ontology authoring.
- **Google Gemini 2.5 Flash:** External LLM service invoked over HTTPS by Google ADK (`GOOGLE_API_KEY`).
- **Cube Core 1.8.39 + DuckDB:** Local analytical engine (`:4000`) queried by EAA's backend via HS256 JWT-authenticated REST calls.
- **SQLite (WAL Mode):** Local persistence (`data/sessions/analytics_sessions.db`) for ADK sessions, analytical context, OIDC auth states, ontology registry, sync nonces, and idempotency records.
- **Firebase Realtime Database:** Cloud persistence used by Valeo Ontology Studio for collaborative ontology project storage.

---

## 5. Overall High-Level Architecture

*Diagrams:* `HLD_ARCHITECTURE_DIAGRAMS/02_overall_high_level_architecture.png` & `03_layered_architecture.png`

EAA is structured into five clean architectural layers plus the external Valeo Ontology Studio authoring application:

- **Layer 1 — Presentation Layer:** React `18.3.1` + Vite `5.4.11` SPA (`frontend/src/App.jsx`, `TransparencyHeader.jsx`, `OntologyLibrary.jsx`, `VisualizationPanel.jsx`) providing the conversational interface, analytics charts, Ontology Library, and Semantic Grounding & Results Inspector.
- **Layer 2 — API and Application Layer:** FastAPI `0.141.1` / Uvicorn `0.54.0` (`backend/api/app.py`) with `ApiSecurityMiddleware`, `SlidingWindowRateLimiter`, `SecurityAuditLogger`, `AuthorizationService`, `SqliteSessionService`, and Ontology/Chat REST endpoints.
- **Layer 3 — AI Orchestration Layer:** Google ADK `2.11.0` `Runner` + `root_agent` (`gemini-2.5-flash`) orchestrating `ontology_lookup`, `cube_metadata_lookup`, `query_cube`, and `result_formatter` with a `90s` execution timeout (`CHAT_EXECUTION_TIMEOUT_SECONDS`).
- **Layer 4 — Knowledge and Analytics Layer:** RDFLib `7.6.0` / SPARQL `1.1` (`OntologyConnector`, `OntologyQueryService`, `OntologyActivationService`) alongside Cube Core `1.8.39` (`CubeClient`, `CubeSchemaValidator`, 8 Cube YAML models).
- **Layer 5 — Data and Persistence Layer:** `automotive_synthetic.duckdb` (`15.7 MB`), SQLite WAL (`analytics_sessions.db`), versioned ontology files (`data/ontologies/imported/`), and Firebase RTDB (for Studio).

---

## 6. Major Architecture Components

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/04_component_interaction_diagram.png`

| Component | Technology | Responsibility | Communicates With |
| :--- | :--- | :--- | :--- |
| **EAA Frontend** | React `18.3.1`, Vite `5.4.11` | Chat workspace, Ontology Library UI, charts, Grounding Inspector | FastAPI Backend (`/api/*`) |
| **FastAPI Backend** | Python `3.10.11`, FastAPI `0.141.1`, Pydantic `2.14.4` | Request validation, middleware, auth, session/ontology/chat APIs | Frontend, ADK, SQLite, Ontology Library, Studio |
| **ADK Agent** | Google ADK `2.11.0` | Orchestrates multi-turn tool calls and enforces grounding rules | FastAPI, Gemini 2.5 Flash, 4 ADK Tools |
| **Gemini** | `gemini-2.5-flash` | Natural-language reasoning, tool selection, grounded synthesis | Google ADK `Runner` |
| **`ontology_lookup`** | Python + RDFLib `7.6.0` | Tiered SPARQL resolution, entity classification, trace & scenario evidence | Active `OntologyConnector`, `OntologyQueryService` |
| **`cube_metadata_lookup`** | Python | Discovers & validates Cube measures, dimensions, segments | `CubeSchemaValidator`, `CubeClient` |
| **`query_cube`** | Python + `httpx` | Enforces RBAC/ABAC and executes JWT-signed Cube queries | `AuthorizationService`, `CubeClient`, Cube Core |
| **`result_formatter`** | Python | Computes deterministic summaries, diffs, and chart series | ADK Agent -> `VisualizationPanel.jsx` |
| **RDFLib & SPARQL** | RDFLib `7.6.0`, SPARQL `1.1` | In-memory RDF/OWL graph parsing and structured graph querying | `OntologyConnector`, `OntologyQueryService` |
| **Ontology Library** | Python + SQLite | Import, sync verification, SHA-256 dedup, immutable versioning | FastAPI, File Storage, `OntologyRegistry`, Connector |
| **Active Ontology Connector** | Python `threading.RLock` | Holds `_SHARED_CONNECTOR` singleton and performs atomic graph swaps | `OntologyActivationService`, `ontology_lookup` |
| **Cube Core** | Cube Core `1.8.39` | Semantic SQL generation, `cube.js` plant filtering | `CubeClient`, DuckDB |
| **DuckDB** | `@cubejs-backend/duckdb-driver` | Embedded analytical engine hosting `automotive_synthetic.duckdb` | Cube Core |
| **SQLite** | `sqlite3` / `aiosqlite 0.22.1` (WAL) | Persists ADK sessions, analytical context, OIDC states, registry, nonces | FastAPI, `OntologyRegistry` |
| **Valeo Ontology Studio** | React `19.0.0`, TS `5.7.3`, Vite `6.1.0` | Collaborative OWL/RDF authoring UI | Studio Express Server, Firebase |
| **Express Sync Service** | Express `4.21.2`, `n3`, `fast-xml-parser` | Authoritative project fetch, Turtle serialization, HMAC-SHA256 signing | Studio UI, Firebase RTDB, EAA `/api/ontologies/sync` |
| **Firebase RTDB** | `firebase ^13.4.0` | Real-time ontology project persistence for Studio | Studio UI & Express Server |

---

## 7. AI Agent Architecture

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/05_ai_agent_execution_diagram.png`

When `POST /api/chat` receives a user question, FastAPI validates `ChatRequest` (up to `16,000` characters), loads the persistent SQLite session and `[SESSION ANALYTICAL CONTEXT]`, and invokes `root_agent` via ADK `Runner` inside a `90`-second `asyncio.wait_for` guard.

The agent follows two complementary execution paths:
- **Path A — Ontology Knowledge Retrieval:** `User Question -> FastAPI -> ADK -> ontology_lookup -> RDFLib -> SPARQL -> Active Graph -> Evidence -> Response`. When the active ontology has `cube_compatible = false` (such as the Valeo Braking System Fault Diagnosis Ontology) or the question is purely semantic/diagnostic, the agent **bypasses Cube Core** completely and answers strictly from `ontology_lookup`.
- **Path B — Quantitative Cube Analytics:** `User Question -> ADK -> ontology_lookup (terminology) -> cube_metadata_lookup -> query_cube -> Cube Core -> DuckDB -> result_formatter -> Response + Charts`.

Finally, `_build_evidence()` in `backend/api/app.py` assembles the structured `evidence` object strictly from observed tool outputs so the UI never displays ungrounded claims.

---

## 8. Ontology Architecture

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/06_ontology_retrieval_architecture.mmd` (`06_ontology_retrieval_architecture.png`)

EAA ingests ontologies from **Manual Upload** (`.ttl`, `.owl`, `.rdf`, `.xml`, `.jsonld`, max `5 MB`) and **Studio Synchronization** (Turtle `.ttl`). After RDFLib parsing and validation, the active graph is queried via `OntologyQueryService` (`backend/ontology/ontology_query.py`).

### Stage 8.3 Tiered Retrieval & Evidence Classification
`ontology_lookup` uses `tiered_sparql_resolution` with deterministic `rank_tier` sorting across five matching tiers:
1. **Exact IRI** (`exact_match`, `relevance_category: exact`)
2. **Local-Name** (`exact_match`, `relevance_category: exact`)
3. **Normalized-Name** (`normalized_name_match`, `relevance_category: high`)
4. **Label** (`rdfs:label` / `skos:prefLabel`, `label_match`, `relevance_category: high`/`medium`)
5. **Description / Comment** (`rdfs:comment`, `description_match`, `relevance_category: low`)

Braking-domain queries skip `query_manufacturing_to_warranty_trace()` (Stage 8.1) and execute `query_braking_diagnostic_evidence()` (Stage 8.2, explicit `indicatesFault` links only) plus `query_scenario_evidence()` (Stage 8.3). Missing ontology relationships (such as absent direct links from `Scenario_Brake_Response_Failure_001` to `Fault_Hypothesis` or `Sensor_Reading`) are **explicitly disclosed** in `missing_relationships` rather than invented.

---

## 9. Studio-to-EAA Integration Architecture

*Diagrams:* `HLD_ARCHITECTURE_DIAGRAMS/08_studio_to_eaa_integration_sequence.png` & `09_hmac_security_flow.png`

Valeo Ontology Studio (`D:\ontology\valeo-webprotege`) integrates with EAA through a server-to-server synchronization workflow:
1. User authors or updates an ontology in Studio's React 19 UI.
2. Studio persists the project in Firebase Realtime Database / local store.
3. Studio's Express 4 server (`server/src/index.ts`, port `4001`) retrieves the authoritative project.
4. `server/src/eaaSync.ts` serializes the project to Turtle (`serializeOntology(project, 'turtle')`).
5. Express signs the canonical request (`POST`, `/api/ontologies/sync`, `timestamp`, `nonce`, `idempotency_key`, `sha256(body)`) using the server-side `EAA_SYNC_SECRET` (**HMAC-SHA256**). **The HMAC secret never leaves the Studio Express server and is never exposed in browser `VITE_*` variables.**
6. EAA (`StudioSyncVerifier` in `backend/ontology_library/synchronizer.py`) validates the signature (`hmac.compare_digest`), `300s` timestamp skew, single-use nonce (`ontology_sync_nonces`), and idempotency key (`ontology_sync_events`).
7. EAA parses and validates the Turtle RDF payload with RDFLib.
8. EAA computes `checksum_sha256`; if unchanged it returns `duplicate_no_change`, otherwise it creates an immutable version `v(N+1)`.
9. The synced ontology appears in EAA's Ontology Library (`is_active = 0`).
10. The user previews classes/triples and explicitly activates the ontology when ready.

---

## 10. Data Flow Architecture

*Diagrams:* `HLD_ARCHITECTURE_DIAGRAMS/05_ai_agent_execution_diagram.png`, `06_ontology_retrieval_architecture.png`, `07_cube_analytics_architecture.png`, `08_studio_to_eaa_integration_sequence.png`, `10_ontology_lifecycle_diagram.png`, `11_active_ontology_switching_diagram.png`, and `14_complete_end_to_end_data_flow_diagram.png`

- **Flow A — User Chat to AI Response:** `React 18 UI -> FastAPI /api/chat -> Google ADK Runner -> Gemini 2.5 Flash -> ADK Tools -> _build_evidence() -> ChatResponse`.
- **Flow B — Ontology Knowledge Retrieval:** `User Question -> ADK -> ontology_lookup -> RDFLib -> SPARQL 1.1 -> Active Ontology Graph -> Classified Evidence & Triples`.
- **Flow C — Cube Analytics:** `User Question -> ADK -> cube_metadata_lookup -> query_cube (RBAC/ABAC + HS256 JWT) -> Cube Core (:4000) -> DuckDB -> result_formatter -> VisualizationPanel`.
- **Flow D — Studio Ontology Synchronization:** `Studio UI -> Firebase RTDB -> Express (:4001) -> HMAC-SHA256 POST /api/ontologies/sync -> FastAPI -> RDFLib Parser -> Versioned Storage -> Ontology Library`.
- **Flow E — Ontology Activation:** `User -> GET /activation-check -> POST /activate -> Pre-Lock Validation -> _SHARED_CONNECTOR_LOCK Atomic Swap -> Updated Active Graph`.

---

## 11. Security Architecture

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/12_security_trust_boundary_diagram.png`

### 11.1 Implemented POC Security Controls & Trust Boundaries
- **Studio-to-EAA Trust Boundary:** HMAC-SHA256 signing, `300s` timestamp skew validation, single-use nonce replay prevention, and idempotency conflict detection (`409 IDEMPOTENCY_CONFLICT`).
- **Browser-to-EAA Trust Boundary:** `ApiSecurityMiddleware` enforces streaming payload limits (`64 KB` default; `5 MB` ontology import/sync), `X-Frame-Options: DENY`, `nosniff`, `Cache-Control: no-store`, correlation IDs (`X-Request-ID`), `ChatRequest` Pydantic validation (`16,000` chars), CSRF token checks (in OIDC mode), and process-local `SlidingWindowRateLimiter`.
- **Backend-to-Cube Trust Boundary:** `AuthorizationService` enforces RBAC/ABAC (`authorize_cube_query()`). `CubeClient` mints short-lived (`300s`) HS256 JWTs on the backend; `cube.js` `queryRewrite()` enforces fail-closed `plantID` filtering.
- **Auditability & Concurrency:** `SecurityAuditLogger` emits redacted JSON audit logs; `_SHARED_CONNECTOR_LOCK` guarantees thread-safe ontology switching; SQLite WAL mode persists sessions safely.

### 11.2 Pending Production Requirements
The POC is **not** production-ready. Corporate OIDC SSO enforcement (`AUTH_MODE=oidc`), production TLS termination, distributed rate limiting (replacing the in-memory `deque`), managed database persistence (replacing local SQLite), operational monitoring, and load testing remain pending.

---

## 12. Deployment and Runtime Architecture

*Diagram:* `HLD_ARCHITECTURE_DIAGRAMS/13_deployment_and_runtime_diagram.png`

| Service | Port | Startup Command | Health Check |
| :--- |---:| :--- | :--- |
| **Cube Core** | `4000` | `cd cube_core && npm run dev` | `http://127.0.0.1:4000/readyz` |
| **Studio Express** | `4001` | `cd valeo-webprotege && npm run dev:server` | `http://127.0.0.1:4001/api/health`, `/api/ready` |
| **EAA FastAPI** | `8000` | `uvicorn backend.api.app:app --host 127.0.0.1 --port 8000` | `http://127.0.0.1:8000/api/health` |
| **EAA Vite** | `5173` | `cd frontend && npm run dev` | `http://127.0.0.1:5173` (proxies `/api` -> `:8000`) |

Startup order: Cube Core (`4000`) -> Studio Express (`4001`) -> EAA FastAPI (`8000`) -> EAA Vite (`5173`). Cloud deployment (e.g., GCP) is not implemented in this POC and is treated strictly as a future consideration.

---

## 13. Reliability and Failure Handling

- **ADK Timeout Handling:** `POST /api/chat` wraps agent execution in `asyncio.wait_for(..., timeout=90.0)` (`CHAT_EXECUTION_TIMEOUT_SECONDS`), returning a controlled error if Gemini or a tool stalls.
- **Validation & Body Limits:** Streaming byte counting in `ApiSecurityMiddleware` returns `HTTP 413` before buffering oversized payloads; Pydantic rejects malformed requests with `422`.
- **HMAC & Sync Failures:** Missing secrets (`503`), expired timestamps/invalid signatures/replayed nonces (`401`), and idempotency payload mismatches (`409`) fail closed and emit redacted `SECURITY_AUDIT` events; identical retries return cached `200` responses.
- **Invalid Imports & Activation Failures:** Corrupt or unsupported ontology files are rejected (`400`/`422`) without mutating the registry. Failed activations fail **before** acquiring `_SHARED_CONNECTOR_LOCK`, leaving the active graph intact.
- **Safe Rollback & Cube Fallbacks:** `POST /api/ontologies/deactivate` atomically restores the default `1,071`-triple ontology. Cube Core unavailability returns `CUBE_CORE_UNAVAILABLE` rather than fabricated numbers.
- **Session Persistence:** SQLite WAL mode with `PRAGMA busy_timeout=5000` and `RLock` transactions preserves ADK sessions across restarts.

---

## 14. Architecture Decisions and Justifications

| Choice | Architectural Justification |
| :--- | :--- |
| **FastAPI + Pydantic** | Async ASGI performance, automatic OpenAPI/Pydantic schema validation, clean middleware composition. |
| **Google ADK + Gemini 2.5 Flash** | Structured tool-calling orchestration with session state management and low-latency reasoning. |
| **RDFLib + SPARQL 1.1** | Standards-compliant in-process RDF/OWL parsing (Turtle, XML, JSON-LD) and deterministic SPARQL querying without external triplestore ops overhead for a POC. |
| **Cube Core + DuckDB** | Governed semantic layer with `cube.js` row-level plant filtering over a fast, zero-ops embedded analytical database (`15.7 MB`). |
| **SQLite (WAL Mode)** | Zero-dependency, transactional persistence for ADK sessions, registry, and sync nonces in a single-node POC. |
| **Firebase RTDB (Studio)** | Real-time collaborative state persistence already integrated into Valeo Ontology Studio. |
| **Server-Side HMAC-SHA256** | Prevents browser secret exposure while guaranteeing authenticity, integrity, and replay protection for Studio syncs. |
| **Immutable Versions + Explicit Activation** | Prevents accidental overwriting of live ontology reasoning; enables safe preview, compatibility checks, and instant rollback. |
| **Separate Ontology & Cube Paths** | Allows non-Cube ontologies (e.g., Braking Fault Diagnosis) to operate cleanly without Cube Core dependencies. |

---

## 15. Constraints and Future Architecture Considerations

- **Current POC Constraints:** Synthetic DuckDB data (`automotive_synthetic.duckdb`), modeled braking scenarios (not validated real-vehicle diagnostics), missing direct RDF links from `Scenario` individuals to `Fault_Hypothesis`/`Sensor_Reading` (disclosed by Stage 8.3), single-node SQLite persistence, and process-local in-memory rate limiting.
- **Future Architecture Considerations:** Corporate OIDC SSO enforcement, production TLS termination, distributed Redis rate limiting, managed database persistence (PostgreSQL/Cloud SQL), centralized observability/alerting, CI/CD, and load/performance testing.

---

## 16. Final Architecture Summary

EAA integrates conversational AI (`Google ADK 2.11.0` + `Gemini 2.5 Flash`), formal semantic knowledge (`RDFLib 7.6.0` / `SPARQL 1.1`), governed quantitative analytics (`Cube Core 1.8.39` + `DuckDB`), and authenticated ontology authoring (`Valeo Ontology Studio` via server-side `HMAC-SHA256`) into a unified, evidence-traceable architecture. Clear trust boundaries, atomic ontology switching, and Stage 8.1–8.3 precision/diagnostic upgrades ensure transparent, grounded responses.

> **Final Status Statement:**  
> *"The EAA architecture has completed its planned Proof-of-Concept engineering scope through Stage 8.3. The architecture is frozen for technical review, documentation, and demonstration. Production deployment requires the separately documented security, infrastructure, data governance, and operational prerequisites."*
