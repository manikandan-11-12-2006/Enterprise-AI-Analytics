# Studio-to-EAA Integration Security Design

## 1. Trust Boundaries
1. **Browser Zone (Untrusted):** Studio React 19 UI and EAA React 18 UI never receive `EAA_SYNC_SECRET` or `ONTOLOGY_SYNC_SECRET`.
2. **Studio Express Server Zone (`:4001`, Trusted):** Holds `EAA_SYNC_SECRET` in server environment only; fetches authoritative project state from `store.ts`/Firebase and signs canonical HTTP requests.
3. **EAA FastAPI Server Zone (`:8000`, Trusted):** Holds `ONTOLOGY_SYNC_SECRET`; enforces `StudioSyncVerifier`, `ApiSecurityMiddleware`, `SlidingWindowRateLimiter`, and `SecurityAuditLogger`.

## 2. Canonical HMAC-SHA256 Signing Format
```text
POST
/api/ontologies/sync
{X-Sync-Timestamp}
{X-Sync-Nonce}
{X-Idempotency-Key}
{SHA256_HEX(raw_body_bytes)}
```
- **Header:** `X-Sync-Signature: sha256=<hex>`
- **Comparison:** Constant-time `hmac.compare_digest(expected_sig, signature.strip())` in `backend/ontology_library/synchronizer.py`.
- **Raw Body Integrity:** Computed directly over raw UTF-8 `body_bytes` before JSON parsing.

## 3. Replay, Skew & Idempotency Controls
- **Timestamp Skew:** Configurable `ONTOLOGY_SYNC_MAX_SKEW_SECONDS` (default `300s`, minimum `30s`).
- **Nonce Replay Protection:** Single-use `X-Sync-Nonce` (`^[A-Za-z0-9._-]{16,128}$`) consumed atomically in SQLite `ontology_sync_nonces`. Retries generate a **fresh** nonce.
- **Logical Idempotency:** `X-Idempotency-Key` (`studio-${safeSlug}-${sha256(turtle)[:24]}`) stored in `ontology_sync_events` with `payload_sha256`. Identical retries return cached `200`; modified payloads with a reused key fail with `409 IDEMPOTENCY_CONFLICT`.

## 4. POC Controls vs. Production Prerequisites
- **Implemented (POC):** Server-side HMAC-SHA256, `300s` skew, nonce store, idempotency cache, `5 MB` streaming body limit, `SECURITY_AUDIT` JSON logging, inactive-by-default imports, atomic `_SHARED_CONNECTOR_LOCK` activation.
- **Pending Production:** Corporate OIDC SSO enforcement, production TLS termination, KMS/Secret Manager secret rotation, distributed Redis rate limiting, managed database persistence, operational monitoring & alerting.
