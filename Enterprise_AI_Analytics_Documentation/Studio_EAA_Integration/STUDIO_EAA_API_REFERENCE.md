# Studio-to-EAA Integration API Reference

All endpoints below are verified directly against `D:\ontology\valeo-webprotege\server\src\index.ts` (Port `4001`) and `D:\AI Analysis Valeo\Enterprise_AI_Analytics\backend\api\app.py` (Port `8000`).

---

## 1. Valeo Ontology Studio Endpoints (`server/src/index.ts`, Port `4001`)

### `GET /api/eaa-sync/status`
- **Purpose:** Returns current EAA synchronization configuration and runtime status without exposing `EAA_SYNC_SECRET`.
- **Authentication:** Local Studio server access.
- **Request Headers / Body:** None.
- **Response (`200 OK`):** `EaaSyncStatus`: `{enabled, configured, status ("not_configured"|"disabled"|"pending"|"syncing"|"synced"|"failed"), eaaBaseUrl, lastSyncStatus, lastSyncAt, lastProjectId, lastVersion, lastError}`.
- **Error Codes:** `500` on unexpected server error.

### `POST /api/eaa-sync/projects/:id`
- **Purpose:** Manually triggers server-side authoritative fetch, Turtle serialization, HMAC-SHA256 signing, and `POST /api/ontologies/sync` to EAA for project `:id`.
- **Authentication:** Local Studio server access (server uses `EAA_SYNC_SECRET`).
- **Request Headers / Body:** Path param `:id`; no request body required.
- **Response (`200 OK`):** `{ok: true, statusCode: 200, syncStatus: "synced", ontologyId, version, importStatus, status: EaaSyncStatus}`.
- **Error Codes:** `400` (invalid project ID or sync disabled), `404` (project not found), `503` (secret/base URL not configured), `502` (EAA unavailable), `504` (timeout after `EAA_SYNC_TIMEOUT_MS`).

---

## 2. EAA Ontology Synchronization & Library Endpoints (`backend/api/app.py`, Port `8000`)

### `POST /api/ontologies/sync`
- **Purpose:** Receives authenticated, replay-protected ontology synchronization payloads from Valeo Ontology Studio.
- **Authentication:** Server-to-server HMAC-SHA256 (`StudioSyncVerifier`) + IP rate limit (`auth_rate_limit`).
- **Request Headers:** `Content-Type: application/json`, `X-Sync-Timestamp`, `X-Sync-Nonce`, `X-Idempotency-Key`, `X-Sync-Signature: sha256=<hex>`.
- **Request Body (`OntologySyncRequest`):** `{source_project_id, ontology_name, ontology_iri, description, format ("turtle"), filename, content, studio_updated_at?}` (max `5,242,880` bytes via `ApiSecurityMiddleware`).
- **Response (`200 OK`):** `OntologyImportResponse`: `{status ("imported"|"duplicate_no_change"), ontology_id, ontology_name, version, checksum_sha256, triple_count, class_count, individual_count, object_property_count, datatype_property_count, validation_status, sync_status, is_active: false, cube_compatible, cube_compatibility_notes}`.
- **Error Codes:** `401` (`SYNC_MISSING_HEADERS`, `SYNC_INVALID_NONCE`, `SYNC_INVALID_IDEMPOTENCY_KEY`, `SYNC_INVALID_TIMESTAMP`, `SYNC_TIMESTAMP_EXPIRED`, `SYNC_INVALID_SIGNATURE`, `SYNC_REPLAY_DETECTED`), `409` (`IDEMPOTENCY_CONFLICT`), `413` (payload > 5 MB), `422` (invalid JSON or RDF validation failure), `429` (rate limit), `503` (`SYNC_NOT_CONFIGURED`).

### `GET /api/ontologies` & `GET /api/ontologies/{ontology_id}`
- **Purpose:** List all registered ontologies (`OntologyLibraryListResponse`) or fetch a single `OntologyRecord`.
- **Authentication:** Session/OIDC auth (when `AUTH_MODE=oidc`).

### `GET /api/ontologies/{ontology_id}/versions`
- **Purpose:** Return immutable version history (`list[OntologyVersionRecord]`).

### `GET /api/ontologies/{ontology_id}/preview` & `GET /api/ontologies/{ontology_id}/download`
- **Purpose:** Inspect parsed classes, individuals, properties, and relationships (`OntologyPreviewResponse`) or download `original` / `normalized` files (`FileResponse`).

### `GET /api/ontologies/{ontology_id}/activation-check`, `POST /api/ontologies/{ontology_id}/activate`, `POST /api/ontologies/deactivate`
- **Purpose:** Dry-run validation & Cube compatibility check (`activation-check`), atomic runtime activation (`activate` with CSRF), and rollback to the default `1,071`-triple automotive ontology (`deactivate` with CSRF).
- **Error Codes:** `404` (ontology/version not found), `422` (corrupt/empty RDF), `403` (CSRF/auth failure).
