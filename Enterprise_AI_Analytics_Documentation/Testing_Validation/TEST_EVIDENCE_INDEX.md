# Test Evidence & Traceability Index

| Claim / Requirement | Source Module | Test Evidence | Verification Type | Status |
|---|---|---|---|---|
| Tiered SPARQL resolution (`exact`, `high`, `medium`, `low`) & `scenario_evidence` | `enterprise_analytics_agent/tools.py`, `backend/ontology/ontology_query.py` | `tests/test_stage8_3_semantic_precision.py` (8/8) | Automated (`unittest`, re-run) | PASS |
| Explicit `indicatesFault`, genuine RDF triples, illustrative confidence, unconfirmed root cause | `backend/ontology/ontology_query.py` (`query_braking_diagnostic_evidence`) | `tests/test_stage8_2_diagnostic_accuracy.py` (6/6) | Automated (`unittest`, re-run) | PASS |
| Braking-only trace isolation & entity classification | `enterprise_analytics_agent/tools.py`, `backend/api/app.py` | `tests/test_stage8_1_precision_inspector.py` (6/6) | Automated (`unittest`, re-run) | PASS |
| Full EAA Python regression suite | `backend/*`, `enterprise_analytics_agent/*` | `tests/test_*.py` (19 files, 100 functions) | Automated (`unittest`, reported baseline) | PASS (100/100 reported) |
| Studio-to-EAA HMAC signing, idempotency, retry nonce, error paths | `D:\ontology\valeo-webprotege\server\src\eaaSync.ts` | `server/src/eaaSync.test.ts` (4/4) | Automated (`tsx --test`, re-run) | PASS |
| EAA HMAC verification, nonce replay, skew, idempotency conflict | `backend/ontology_library/synchronizer.py` | `tests/test_ontology_library.py` | Automated (`unittest`) | PASS |
| Atomic ontology activation, failure isolation & default rollback | `backend/ontology_library/activation.py`, `ontology_connector.py` | `tests/test_stage5_activation.py` | Automated (`unittest`) | PASS |
| RBAC/ABAC, OIDC PKCE, rate limiter, redaction, 413 body limits | `backend/auth/*`, `backend/security/*` | `tests/test_phase14_3_oidc.py`, `14_4`, `14_5` | Automated (`unittest`) | PASS |
| EAA & Studio production builds | `frontend/`, `D:\ontology\valeo-webprotege\` | `npm run build` | Build (re-run) | PASS |
| Live 4-service stack & braking diagnostic Inspector UI | `:4000`, `:4001`, `:8000`, `:5173`, `frontend/src/App.jsx` | Reported Stage 8.3 live verification (no screenshots saved in repo) | Live / Manual Browser | PASS (Reported) |
| Corporate OIDC enforcement, TLS, distributed rate limiting, load testing | N/A (Production Prerequisites) | None | N/A | NOT TESTED |
