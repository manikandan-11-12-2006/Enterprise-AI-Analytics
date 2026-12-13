# API Reference — EAA & Valeo Ontology Studio

**Note:** All endpoints documented below were verified directly against `backend/api/app.py` (EAA FastAPI, port `8000`) and `server/src/index.ts` (Studio Express, port `4001`).

---

## 1. Enterprise AI Analytics (EAA) FastAPI Endpoints

### 1.1 Health & Authentication

| Method | Endpoint | Purpose | Authorization | Request | Response |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/health`, `/health` | Service health, Cube mode/connectivity, active ontology stats | Public (Rate-limited) | None | `{status, cube_execution_mode, cube_connectivity, cube_schema_validation_status, ontology, auth}` |
| `GET` | `/api/auth/status` | Current authentication mode, user claims, and CSRF token | Public | Session cookie / Bearer | `{auth_mode, authenticated, user, csrf_token}` |
| `GET` | `/api/auth/login` | Initiate OIDC PKCE authorization code flow | Public (OIDC mode) | `?redirect_to=/` | `302 Redirect` to IdP |
| `GET` | `/api/auth/callback` | Handle OIDC IdP callback, verify state/nonce/ID token, set session cookie | Public (OIDC mode) | `?code=...&state=...` | `302 Redirect` + `Set-Cookie: eai_auth_session` |
| `POST` | `/api/auth/logout` | Revoke auth session and clear cookie | Authenticated + CSRF | Cookie + `X-CSRF-Token` | `{status: "logged_out"}` |

### 1.2 Ontology Summary & Library Management

| Method | Endpoint | Purpose | Authorization | Request | Response |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/ontology/summary` | Active ontology metadata, triple/class counts, and Cube catalog | Authenticated (when OIDC enabled) | None | `{ontology, cube_catalog, active_ontology}` |
| `GET` | `/api/ontologies` | List all registered ontologies and sync status | Authenticated | None | `OntologyLibraryListResponse` |
| `POST` | `/api/ontologies/import` | Manual multipart upload (`.ttl`, `.owl`, `.rdf`, `.xml`, `.jsonld`, max 5 MB) | Authenticated + CSRF | `multipart/form-data` (`file`, `ontology_name`, `description`) | `OntologyImportResponse` |
| `POST` | `/api/ontologies/sync` | Receive authenticated ontology sync from Valeo Ontology Studio | HMAC-SHA256 + Timestamp + Nonce + Idempotency | `OntologySyncRequest` JSON + `X-Sync-*` headers | `OntologyImportResponse` |
| `GET` | `/api/ontologies/active` | Get currently active ontology status & compatibility notes | Authenticated | None | Active ontology status dict |
| `POST` | `/api/ontologies/deactivate` | Roll back active ontology to default `automotive_enterprise_intelligence.ttl` | Authenticated + CSRF | None | Default ontology status dict |
| `GET` | `/api/ontologies/{ontology_id}` | Get registry metadata for a specific ontology | Authenticated | Path: `ontology_id` | `OntologyRecord` |
| `GET` | `/api/ontologies/{ontology_id}/versions` | List immutable version history (`v1..vN`) | Authenticated | Path: `ontology_id` | `list[OntologyVersionRecord]` |
| `GET` | `/api/ontologies/{ontology_id}/preview` | Preview classes, individuals, properties, and relationships | Authenticated | Path: `ontology_id`, `?version=N` | `OntologyPreviewResponse` |
| `GET` | `/api/ontologies/{ontology_id}/download` | Download stored original or normalized ontology file | Authenticated | Path: `ontology_id`, `?version=N&kind=original\|normalized` | File download (`FileResponse`) |
| `GET` | `/api/ontologies/{ontology_id}/activation-check` | Dry-run validation & Cube compatibility check before switching | Authenticated | Path: `ontology_id`, `?version=N` | `{eligible, cube_compatible, cube_compatibility_notes, ...}` |
| `POST` | `/api/ontologies/{ontology_id}/activate` | Atomically validate and switch active shared RDFLib graph | Authenticated + CSRF | Path: `ontology_id`, `?version=N` | Activated ontology status dict |
| `POST` | `/api/ontologies/{ontology_id}/deactivate` | Alias to roll back to default ontology | Authenticated + CSRF | Path: `ontology_id` | Default ontology status dict |
| `DELETE` | `/api/ontologies/{ontology_id}` | Delete an inactive, non-protected imported ontology | Authenticated + CSRF | Path: `ontology_id` | `{status: "deleted", ontology_id}` |

### 1.3 Conversational AI & Analytics

| Method | Endpoint | Purpose | Authorization | Request | Response |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/chat`, `/api/query` | Execute natural-language query via Google ADK + Gemini 2.5 Flash | Authenticated + CSRF + Rate Limit | `ChatRequest`: `{message (1..16000 chars), session_id?, user_id?}` | `ChatResponse`: `{session_id, user_id, question, answer, tool_calls, ontology_context, cube_metadata, query_result, formatted_result, data_sources, cube_schema_validation_status, evidence, analytical_context, follow_up_suggestions}` |

---

## 2. Valeo Ontology Studio Express Endpoints (`server/src/index.ts`, Port `4001`)

| Method | Endpoint | Purpose | Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Studio Express health check | None | `{status: "ok", ...}` |
| `GET` | `/api/ready` | Studio readiness check (store/Firebase connectivity) | None | `{ready: true/false}` |
| `GET` | `/api/projects` | List ontology projects | None | Array of `OntologyProject` |
| `POST` | `/api/projects` | Create new ontology project | JSON project metadata | Created `OntologyProject` |
| `POST` | `/api/projects/upload` | Upload OWL/RDF/Turtle file to create project | `multipart/form-data` (`file`) | Created `OntologyProject` |
| `GET` | `/api/projects/:id` | Retrieve full project details | Path: `id` | `OntologyProject` |
| `DELETE` | `/api/projects/:id` | Delete ontology project | Path: `id` | `{deleted: true}` |
| `GET` | `/api/projects/:id/export` | Export project as Turtle / OWL / JSON | Path: `id`, `?format=...` | Serialized ontology file |
| `PUT` | `/api/projects/:id/entities` | Update entities/relationships (triggers EAA sync if enabled) | JSON entity payload | Updated project + sync status |
| `DELETE` | `/api/projects/:id/entities` | Delete entities/relationships | JSON entity IDs | Updated project |
| `GET` | `/api/eaa-sync/status` | Return EAA sync configuration/status (never exposes `EAA_SYNC_SECRET`) | None | `EaaSyncStatus` |
| `POST` | `/api/eaa-sync/projects/:id` | Manually trigger signed sync of project `:id` to EAA | Path: `id` | `EaaSyncResult` |
