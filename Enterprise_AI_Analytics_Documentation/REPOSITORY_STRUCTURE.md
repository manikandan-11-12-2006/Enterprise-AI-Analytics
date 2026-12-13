# Repository Structure & Module Responsibility Reference

**Project:** Enterprise AI Analytics (EAA) & Valeo Ontology Studio Integration  
**Engineering Status:** Frozen after Stage 8.3 (Proof of Concept, Synthetic Automotive Data)

---

## 1. Enterprise AI Analytics (`D:\AI Analysis Valeo\Enterprise_AI_Analytics`)

```text
Enterprise_AI_Analytics/
├── .env.example                    # Environment configuration template (secrets masked)
├── requirements.txt                # Core Python dependencies (google-adk==2.11.0, rdflib==7.6.0, python-dotenv)
├── backend/
│   ├── api/
│   │   ├── app.py                  # FastAPI app factory, middleware, auth/ontology/chat routes, _build_evidence()
│   │   └── session_store.py        # SQLite WAL-mode persistence for ADK sessions, events, and analytical context
│   ├── auth/
│   │   ├── authorization.py        # Centralized RBAC + ABAC authorization for Cube domains, members, and plants
│   │   ├── auth_session_store.py   # SQLite store for OIDC PKCE states and authenticated user sessions
│   │   ├── oidc_config.py          # OIDC/auth environment configuration loader
│   │   └── oidc_verifier.py        # OIDC ID token and JWT signature verification
│   ├── cube/
│   │   ├── cube_client.py          # Backend-only Cube Core REST client with HS256 JWT signing
│   │   ├── cube_config.py          # Cube execution mode (live vs synthetic), URL, timeout, secret config
│   │   └── cube_schema_validator.py# Validates Cube Core /meta schemas against ontology mappings
│   ├── ontology/
│   │   ├── cube_semantic_mapper.py # Maps OWL/RDF classes & properties to Cube measures/dimensions
│   │   ├── ontology_config.py      # Default ontology path & base automotive namespace
│   │   ├── ontology_connector.py   # Thread-safe _SHARED_CONNECTOR singleton & atomic graph swapper
│   │   ├── ontology_loader.py      # Loads Turtle, RDF/XML, and JSON-LD into RDFLib Graph
│   │   ├── ontology_parser.py      # Extracts classes, individuals, properties, namespaces
│   │   ├── ontology_query.py       # SPARQL 1.1 queries, braking diagnostic evidence, scenario evidence (Stages 8.1–8.3)
│   │   ├── ontology_service.py     # High-level ontology query facade
│   │   └── ontology_validator.py   # Validates loaded ontology graphs and non-empty triples
│   ├── ontology_library/
│   │   ├── activation.py           # Pre-activation checks, Cube compatibility, atomic activation & default rollback
│   │   ├── importer.py             # Manual ontology upload ingestion service
│   │   ├── parser.py               # Multi-format ontology parsing & Turtle normalization
│   │   ├── registry.py             # SQLite registry for ontologies, immutable versions, sync nonces & idempotency
│   │   ├── schemas.py              # Pydantic models for library, import, sync, and preview responses
│   │   ├── storage.py              # File storage for original.<ext>, normalized.ttl, and metadata.json
│   │   ├── synchronizer.py         # StudioSyncVerifier (HMAC-SHA256, 300s skew, nonce, idempotency)
│   │   └── version_manager.py      # SHA-256 deduplication and immutable v1..vN version allocation
│   └── security/
│       ├── audit_logger.py         # Structured JSON security audit logger with sensitive-field redaction
│       ├── middleware.py           # ApiSecurityMiddleware (correlation IDs, security headers, streaming body limits)
│       └── rate_limiter.py         # Thread-safe SlidingWindowRateLimiter (process-local deque)
├── enterprise_analytics_agent/
│   ├── agent.py                    # Google ADK root_agent (Gemini 2.5 Flash) & AGENT_INSTRUCTION
│   └── tools.py                    # 4 ADK tools: ontology_lookup, cube_metadata_lookup, query_cube, result_formatter
├── cube_core/
│   ├── cube.js                     # Fail-closed queryRewrite() injecting plantID filters from JWT securityContext
│   ├── package.json                # @cubejs-backend/server 1.8.39 & @cubejs-backend/duckdb-driver 1.8.39
│   ├── data/automotive_synthetic.duckdb # Synthetic automotive analytical database (15.7 MB)
│   └── model/cubes/                # 8 Cube YAML models: ADASValidation, Finance, Product, Production, Quality, Sales, Supplier, Warranty
├── data/
│   ├── ontology/automotive_enterprise_intelligence.ttl # Default ontology (1,071 triples)
│   ├── ontologies/imported/        # Versioned imported/synced ontologies (e.g., braking ontology: 532 triples)
│   └── sessions/analytics_sessions.db # SQLite WAL database for sessions, registry, and auth states
├── frontend/
│   ├── package.json                # React 18.3.1, Vite 5.4.11
│   ├── vite.config.js              # Dev server (port 5173) proxying /api -> http://127.0.0.1:8000
│   └── src/
│       ├── App.jsx                 # Main chat workspace, Semantic Grounding & Results Inspector, tab navigation
│       └── components/
│           ├── TransparencyHeader.jsx # Live API, mode, Cube, schema, ontology & auth status pills
│           ├── OntologyLibrary.jsx    # Upload, version history, preview, activation & default rollback UI
│           └── VisualizationPanel.jsx # Bar/line/table charts and comparison summary cards
└── tests/                          # Automated unittest regression suite (100/100 reported post-Stage 8.3)
```

---

## 2. Valeo Ontology Studio (`D:\ontology\valeo-webprotege`)

```text
valeo-webprotege/
├── package.json                    # React 19.0.0, TypeScript 5.7.3, Vite 6.1.0, Express 4.21.2, Firebase 13.4.0, n3 1.24.0
├── vite.config.ts                  # Dev server (port 5173) proxying /api -> http://127.0.0.1:4001
├── .env.example                    # Studio runtime, Firebase RTDB, and server-side EAA_SYNC_* configuration
├── server/src/
│   ├── index.ts                    # Express 4 server (port 4001): project CRUD, upload, export, EAA sync triggers
│   ├── eaaSync.ts                  # Authoritative fetch, Turtle serialization, canonical HMAC-SHA256 signing & sync client
│   ├── eaaSync.test.ts             # Node.js tsx test suite (4/4 passing)
│   ├── store.ts                    # Project persistence (Firebase RTDB / local data/projects.json)
│   ├── owlParser.ts                # Server-side OWL/RDF/Turtle parsing and serialization
│   └── seedData.ts                 # Initial seed ontology projects
├── shared/                         # Shared TypeScript types, OWL parser, Firebase codec, Valeo relationship definitions
└── src/
    ├── App.tsx                     # Main Studio workspace
    ├── api.ts                      # Frontend API client for Express server
    ├── firebase.ts                 # Firebase Web SDK integration
    └── components/                 # EntityEditor, HierarchyTree, OntologyGraph, OntologyWorkspace, ProjectDashboard, RelationshipBuilder
```
