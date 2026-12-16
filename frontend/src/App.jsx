import React, { useEffect, useRef, useState } from "react";
import TransparencyHeader from "./components/TransparencyHeader.jsx";
import VisualizationPanel from "./components/VisualizationPanel.jsx";
import FormattedMessage from "./components/FormattedMessage.jsx";
import PinnedDashboard from "./components/PinnedDashboard.jsx";
import ConversationSidebar from "./components/ConversationSidebar.jsx";
import AddOntologyModal from "./components/AddOntologyModal.jsx";

const SESSIONS_STORAGE_KEY = "eaa_saved_sessions_v1";
const PINNED_STORAGE_KEY = "eaa_pinned_dashboard_v1";

const PROGRESS_STAGES = [
  "Resolving RDFLib/SPARQL ontology & Cube schema...",
  "Querying live Cube Core & DuckDB...",
  "Synthesizing answer & formatting visualization...",
];

const SAMPLE_PROMPTS = [
  "Show total production quantity by plant.",
  "Show the available ADAS products.",
  "Show critical defects by production batch.",
  "Compare production cost and revenue by product.",
  "Show purchase order quantities by customer.",
  "Compare suppliers by their performance ratings.",
  "Show ADAS validation test counts by month.",
  "Show warranty claim costs by product.",
  "Trace the AEB manufacturing batch to its warranty claim.",
  "What about profit margin?",
];

function getSchemaPillClass(status) {
  if (status === "verified") return "ok";
  if (status === "error" || status === "mismatch" || status === "failed" || status === "rejected") {
    return "err";
  }
  return "warn";
}

export default function App() {
  const [health, setHealth] = useState(null);
  const [summary, setSummary] = useState(null);
  const [activeOntology, setActiveOntology] = useState(null);
  const [authStatus, setAuthStatus] = useState(null);
  const [apiError, setApiError] = useState(null);
  const [sessionId, setSessionId] = useState(() => `sess-${Date.now()}`);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [messages, setMessages] = useState([]);
  const [activeTurn, setActiveTurn] = useState(null);
  const [activeTab, setActiveTab] = useState("analytics");
  const [inspectorTab, setInspectorTab] = useState("results");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [addOntologyOpen, setAddOntologyOpen] = useState(false);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [savedSessions, setSavedSessions] = useState(() => {
    try {
      const raw = localStorage.getItem(SESSIONS_STORAGE_KEY);
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  });
  const [pinnedItems, setPinnedItems] = useState(() => {
    try {
      const raw = localStorage.getItem(PINNED_STORAGE_KEY);
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  });
  const inFlightRef = useRef(false);

  useEffect(() => {
    if (!loading) {
      setElapsedMs(0);
      return undefined;
    }
    const start = Date.now();
    const timer = setInterval(() => setElapsedMs(Date.now() - start), 150);
    return () => clearInterval(timer);
  }, [loading]);

  useEffect(() => {
    try {
      localStorage.setItem(PINNED_STORAGE_KEY, JSON.stringify(pinnedItems));
    } catch {
      // Ignore storage quota errors
    }
  }, [pinnedItems]);

  useEffect(() => {
    if (messages.length === 0) return;
    const currentOntId =
      activeTurn?.ontology_context?.active_ontology_id ||
      activeOntology?.ontology_id ||
      "default-automotive";
    const currentOntName =
      activeTurn?.ontology_context?.active_ontology_name ||
      activeOntology?.ontology_name ||
      summary?.metadata?.label ||
      "Automotive Enterprise Intelligence Ontology";

    setSavedSessions((prev) => {
      const existing = prev.find((s) => s.sessionId === sessionId);
      const firstUser = messages.find((m) => m.role === "user");
      const title = (firstUser?.text || "Untitled Conversation").slice(0, 52);
      const entry = {
        sessionId,
        title,
        ontologyId: existing?.ontologyId || currentOntId,
        ontologyName: existing?.ontologyName || currentOntName,
        pinned: Boolean(existing?.pinned),
        updatedAt: Date.now(),
        messages: messages.slice(-24),
        activeTurn,
      };
      const next = [entry, ...prev.filter((s) => s.sessionId !== sessionId)].slice(0, 30);
      try {
        localStorage.setItem(SESSIONS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  }, [messages, activeTurn, sessionId, summary, activeOntology]);

  function refreshOntologyStatus() {
    fetch("/api/health", { credentials: "include" })
      .then((r) => {
        if (!r.ok) throw new Error(`Health check failed (HTTP ${r.status})`);
        return r.json();
      })
      .then((data) => {
        setHealth(data);
        setApiError(null);
      })
      .catch((err) => {
        setHealth({ status: "unreachable" });
        setApiError(err.message);
      });

    fetch("/api/ontology/summary", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then(setSummary)
      .catch(() => null);

    fetch("/api/ontologies/active", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data) setActiveOntology(data);
      })
      .catch(() => null);
  }

  useEffect(() => {
    fetch("/api/auth/status", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data) setAuthStatus(data);
      })
      .catch(() => null);

    refreshOntologyStatus();
  }, []);

  function formatApiError(status, payload, rawText) {
    const fallbackByStatus = {
      400: "Bad request. Please check your question format.",
      401: "Authentication required. Please sign in.",
      403: "Access denied. You do not have permission for this action.",
      413: "Request payload is too large. Please shorten your prompt.",
      422: "Validation error. Your question may exceed the maximum allowed length or format.",
      429: "Rate limit or AI quota exceeded. Please wait a moment and retry.",
      500: "Internal server error while processing your request.",
      502: "Upstream AI service failed to respond.",
      503: "Analytics service is temporarily unavailable.",
      504: "Request timed out while waiting for the analytics agent.",
    };

    const detail = payload?.detail ?? payload?.message ?? payload?.error;
    if (typeof detail === "string" && detail.trim()) {
      return `HTTP ${status}: ${detail.trim()}`;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const msgs = detail
        .slice(0, 3)
        .map((item) => {
          if (typeof item === "string") return item;
          if (item && typeof item === "object") {
            const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
            const msg = item.msg || item.message || item.type || "Invalid input";
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .filter(Boolean);
      if (msgs.length > 0) {
        return `HTTP ${status}: ${msgs.join("; ")}`;
      }
    }
    if (detail && typeof detail === "object") {
      const nested = detail.message || detail.error || detail.reason;
      if (typeof nested === "string" && nested.trim()) {
        return `HTTP ${status}: ${nested.trim()}`;
      }
    }
    if (fallbackByStatus[status]) {
      return `HTTP ${status}: ${fallbackByStatus[status]}`;
    }
    if (rawText && typeof rawText === "string" && !rawText.trim().startsWith("<")) {
      return `HTTP ${status}: ${rawText.trim().slice(0, 180)}`;
    }
    return `HTTP ${status}: Unexpected server error.`;
  }

  async function sendQuestion(questionText, { isRetry = false } = {}) {
    const q = questionText.trim();
    if (!q || loading || inFlightRef.current) return;

    inFlightRef.current = true;
    setLoading(true);
    if (!isRetry) {
      setInput("");
      setMessages((prev) => [...prev, { role: "user", text: q }]);
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 95000);

    try {
      const headers = { "Content-Type": "application/json" };
      if (authStatus?.csrf_token) {
        headers["X-CSRF-Token"] = authStatus.csrf_token;
      }
      const resp = await fetch("/api/chat", {
        method: "POST",
        credentials: "include",
        headers,
        signal: controller.signal,
        body: JSON.stringify({ message: q, session_id: sessionId }),
      });
      const rawText = await resp.text();
      let data = null;
      if (rawText) {
        try {
          data = JSON.parse(rawText);
        } catch {
          data = null;
        }
      }
      if (resp.status === 401) {
        setAuthStatus((prev) => (prev ? { ...prev, authenticated: false, user: null, csrf_token: null } : prev));
        throw new Error(formatApiError(401, data, rawText));
      }
      if (!resp.ok) {
        throw new Error(formatApiError(resp.status, data, rawText));
      }
      if (!data || typeof data !== "object") {
        throw new Error("Invalid non-JSON response received from backend.");
      }
      setMessages((prev) => [
        ...prev,
        { role: "assistant", text: data.answer || "(No text response)", payload: data },
      ]);
      setActiveTurn(data);
    } catch (err) {
      let msg = "Unexpected error.";
      if (err?.name === "AbortError") {
        msg = "Request timed out after 95 seconds. Please narrow your question and retry.";
      } else if (err instanceof TypeError) {
        msg = "Network error: Unable to reach the analytics backend.";
      } else if (typeof err?.message === "string" && err.message && err.message !== "[object Object]") {
        msg = err.message;
      }
      setMessages((prev) => [
        ...prev,
        {
          role: "error",
          text: `Request failed: ${msg}`,
          retryQuestion: q,
        },
      ]);
    } finally {
      clearTimeout(timeoutId);
      inFlightRef.current = false;
      setLoading(false);
    }
  }

  async function handleLogout() {
    try {
      const headers = {};
      if (authStatus?.csrf_token) {
        headers["X-CSRF-Token"] = authStatus.csrf_token;
      }
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "include",
        headers,
      });
    } finally {
      setAuthStatus((prev) =>
        prev ? { ...prev, authenticated: false, user: null, csrf_token: null } : prev
      );
      setMessages([]);
      setActiveTurn(null);
      setSessionId(`sess-${Date.now()}`);
    }
  }

  function handleSubmit(e) {
    e.preventDefault();
    sendQuestion(input);
  }

  function handleNewSession() {
    setSessionId(`sess-${Date.now()}`);
    setMessages([]);
    setActiveTurn(null);
  }

  async function switchBackendOntology(targetId, targetName) {
    if (!targetId) return;
    if (activeOntology?.ontology_id === targetId) return;
    try {
      const headers = {};
      if (authStatus?.csrf_token) {
        headers["X-CSRF-Token"] = authStatus.csrf_token;
      }
      const endpoint =
        targetId === "default-automotive"
          ? "/api/ontologies/deactivate"
          : `/api/ontologies/${encodeURIComponent(targetId)}/activate`;
      const resp = await fetch(endpoint, {
        method: "POST",
        credentials: "include",
        headers,
      });
      if (resp.ok) {
        setActiveOntology((prev) => ({
          ...(prev || {}),
          ontology_id: targetId,
          ontology_name: targetName || prev?.ontology_name || targetId,
        }));
        refreshOntologyStatus();
      }
    } catch {
      // Ignore silent switch failures
    }
  }

  async function handleSelectSession(targetId) {
    const found = savedSessions.find((s) => s.sessionId === targetId);
    if (!found) return;
    setSessionId(found.sessionId);
    setMessages(found.messages || []);
    setActiveTurn(found.activeTurn || null);
    setActiveTab("analytics");
    if (found.ontologyId) {
      await switchBackendOntology(found.ontologyId, found.ontologyName);
    }
  }

  async function handleNewChatInOntology(targetId, targetName) {
    setActiveTab("analytics");
    handleNewSession();
    await switchBackendOntology(targetId, targetName);
  }

  function handleTogglePinSession(targetId) {
    setSavedSessions((prev) => {
      const next = prev.map((s) =>
        s.sessionId === targetId ? { ...s, pinned: !s.pinned } : s
      );
      try {
        localStorage.setItem(SESSIONS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  }

  function handleDeleteSession(targetId) {
    setSavedSessions((prev) => {
      const next = prev.filter((s) => s.sessionId !== targetId);
      try {
        localStorage.setItem(SESSIONS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
    if (targetId === sessionId) {
      handleNewSession();
    }
  }

  function handlePinActiveTurn() {
    if (!activeTurn) return;
    const q = activeTurn.question || "Saved Analysis";
    const already = pinnedItems.some((p) => p.question === q);
    if (already) return;
    setPinnedItems((prev) => [
      {
        id: `pin-${Date.now()}`,
        question: q,
        pinnedAt: Date.now(),
        formattedResult: activeTurn.formatted_result,
        queryResult: activeTurn.query_result,
        cubeMetadata: activeTurn.cube_metadata,
      },
      ...prev,
    ]);
  }

  const isCurrentTurnPinned = Boolean(
    activeTurn?.question && pinnedItems.some((p) => p.question === activeTurn.question)
  );

  const progressStageIdx = elapsedMs < 900 ? 0 : elapsedMs < 2400 ? 1 : 2;

  const cubes = summary?.cube_catalog?.cubes ? Object.keys(summary.cube_catalog.cubes) : [];
  const ontMatches = activeTurn?.ontology_context?.matches || [];
  const traceRows = activeTurn?.ontology_context?.cross_domain_trace?.sparql_trace_rows || [];
  const followUps = activeTurn?.follow_up_suggestions || [];
  const evidence = activeTurn?.evidence || null;
  const schemaStatus =
    activeTurn?.cube_schema_validation_status ??
    health?.cube_schema_validation_status ??
    "Unknown";

  const hasResultsSection = Boolean(
    activeTurn &&
      (activeTurn.formatted_result ||
        activeTurn.query_result ||
        activeTurn.cube_metadata?.valid === false)
  );

  const queryDataSource =
    activeTurn?.formatted_result?.data_source ||
    activeTurn?.query_result?.data_source ||
    activeTurn?.cube_metadata?.execution_backend ||
    "Not available";

  const requiresSsoLogin = authStatus?.auth_mode === "oidc" && !authStatus?.authenticated;

  return (
    <div className="app-shell">
      <TransparencyHeader
        health={health}
        summary={summary}
        activeTurn={activeTurn}
        authStatus={authStatus}
        onLogout={handleLogout}
      />

      {requiresSsoLogin ? (
        <main className="sso-gate">
          <section className="card sso-card">
            <h2>Enterprise Single Sign-On Required</h2>
            <p className="muted">
              Sign in with your configured OpenID Connect identity provider to access automotive
              ontology analytics and plant-authorized Cube queries.
            </p>
            <a className="btn sso-btn" href="/api/auth/login?next=/">
              Sign in with Enterprise SSO
            </a>
          </section>
        </main>
      ) : (
      <div className="workspace-shell">
        <ConversationSidebar
          sessions={savedSessions}
          activeSessionId={sessionId}
          activeOntologyId={activeOntology?.ontology_id || "default-automotive"}
          activeOntologyName={
            activeOntology?.ontology_name ||
            summary?.metadata?.label ||
            "Automotive Enterprise Intelligence Ontology"
          }
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
          onNewChat={() => {
            setActiveTab("analytics");
            handleNewSession();
          }}
          onNewChatInOntology={handleNewChatInOntology}
          onOpenAddOntology={() => setAddOntologyOpen(true)}
          onSelectSession={handleSelectSession}
          onTogglePinSession={handleTogglePinSession}
          onDeleteSession={handleDeleteSession}
        />
        <AddOntologyModal
          open={addOntologyOpen}
          activeOntologyId={activeOntology?.ontology_id || "default-automotive"}
          authStatus={authStatus}
          onClose={() => setAddOntologyOpen(false)}
          onSelectOntology={(id, name) => handleNewChatInOntology(id, name)}
          onImportedOntology={(id, name) => handleNewChatInOntology(id, name)}
        />
        <div className="workspace-content">
      <nav className="nav-tabs" aria-label="Workspace Sections">
        <button
          type="button"
          className={`nav-tab ${activeTab === "analytics" ? "active" : ""}`}
          onClick={() => setActiveTab("analytics")}
        >
          Analytics
        </button>
        <button
          type="button"
          className={`nav-tab ${activeTab === "dashboard" ? "active" : ""}`}
          onClick={() => setActiveTab("dashboard")}
        >
          Pinned Dashboard ({pinnedItems.length})
        </button>
      </nav>
      {activeTab === "dashboard" ? (
        <PinnedDashboard
          pinnedItems={pinnedItems}
          onUnpin={(id) => setPinnedItems((prev) => prev.filter((p) => p.id !== id))}
          onClearAll={() => setPinnedItems([])}
          onRunInChat={(q) => {
            setActiveTab("analytics");
            sendQuestion(q);
          }}
        />
      ) : (
      <main className="main-grid">
        <section className="card">
          <div className="card-header">
            <h2>Analytics &amp; Ontology Assistant</h2>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="mono">Session: {sessionId.slice(-8)}</span>
              <button type="button" className="btn secondary" onClick={handleNewSession}>
                New Chat
              </button>
            </div>
          </div>

          <div className="prompt-chips">
            {SAMPLE_PROMPTS.map((p) => (
              <button
                key={p}
                type="button"
                className="chip"
                disabled={loading}
                onClick={() => sendQuestion(p)}
              >
                {p}
              </button>
            ))}
          </div>

          <div className="chat-log">
            {apiError && (
              <div className="alert-box err">
                <div className="alert-title">Backend Connection Error</div>
                <div>{apiError}</div>
              </div>
            )}
            {messages.length === 0 && (
              <div className="empty-note">
                Ask a natural-language question across any of the 8 automotive domains, ask
                follow-up refinements, or click a sample prompt above.
              </div>
            )}
            {messages.map((m, idx) => (
              <div
                key={idx}
                className={`msg ${m.role}`}
                onClick={() => m.payload && setActiveTurn(m.payload)}
                style={{ cursor: m.payload ? "pointer" : "default" }}
              >
                <div className="msg-role">
                  {m.role === "user"
                    ? "User Question"
                    : m.role === "error"
                    ? "Error"
                    : "Agent Response"}
                </div>
                <div className="msg-body">
                  {m.role === "assistant" ? <FormattedMessage text={m.text} /> : m.text}
                </div>
                {m.role === "error" && m.retryQuestion && (
                  <button
                    type="button"
                    className="btn retry"
                    disabled={loading}
                    onClick={() => sendQuestion(m.retryQuestion, { isRetry: true })}
                  >
                    Retry Request
                  </button>
                )}
              </div>
            ))}
            {loading && (
              <div className="progress-card">
                <div className="progress-header">
                  <span className="progress-dot" />
                  <strong>Processing query</strong>
                  <span className="mono muted" style={{ marginLeft: "auto" }}>
                    {(elapsedMs / 1000).toFixed(1)}s
                  </span>
                </div>
                <div className="progress-steps">
                  {PROGRESS_STAGES.map((label, idx) => (
                    <div
                      key={label}
                      className={`progress-step ${
                        idx < progressStageIdx ? "done" : idx === progressStageIdx ? "active" : ""
                      }`}
                    >
                      <span>{idx < progressStageIdx ? "✓" : idx === progressStageIdx ? "●" : "○"}</span>
                      <span>{label}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {followUps.length > 0 && (
            <div className="followup-bar">
              <span className="mono" style={{ alignSelf: "center", color: "#94a3b8" }}>
                Follow-ups:
              </span>
              {followUps.map((f) => (
                <button
                  key={f}
                  type="button"
                  className="chip"
                  disabled={loading}
                  onClick={() => sendQuestion(f)}
                >
                  {f}
                </button>
              ))}
            </div>
          )}

          <form className="chat-form" onSubmit={handleSubmit}>
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about production, quality defects, finance, sales, suppliers, ADAS tests, or warranty..."
              disabled={loading}
            />
            <button type="submit" className="btn" disabled={loading || !input.trim()}>
              Send
            </button>
          </form>
        </section>

        <section className="card">
          <div className="card-header">
            <h2>Semantic Grounding &amp; Results Inspector</h2>
            <span className={`pill ${getSchemaPillClass(schemaStatus)}`}>
              Schema Validation: {schemaStatus}
            </span>
          </div>

          <div className="inspector-body">
            {!activeTurn ? (
              <div className="section">
                <h3>
                  Available Ontology Cubes (Schema Status:{" "}
                  {health?.cube_schema_validation_status ??
                    summary?.cube_catalog?.cube_schema_validation_status ??
                    "Unknown"}
                  )
                </h3>
                {cubes.length === 0 ? (
                  <div className="empty-note">Cube catalog not available yet.</div>
                ) : (
                  <div className="item-list">
                    {cubes.map((c) => {
                      const def = summary.cube_catalog.cubes[c];
                      return (
                        <div key={c} className="item-box">
                          <strong>{c}</strong>{" "}
                          <span className="mono">
                            measures: {Object.keys(def.measures || {}).length} | dimensions:{" "}
                            {Object.keys(def.dimensions || {}).length}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            ) : (
              <>
                <div className="inspector-subtabs" role="tablist" aria-label="Inspector Views">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "results"}
                    className={`inspector-subtab ${inspectorTab === "results" ? "active" : ""}`}
                    onClick={() => setInspectorTab("results")}
                  >
                    Results &amp; Charts
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "ontology"}
                    className={`inspector-subtab ${inspectorTab === "ontology" ? "active" : ""}`}
                    onClick={() => setInspectorTab("ontology")}
                  >
                    Ontology ({ontMatches.length})
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "evidence"}
                    className={`inspector-subtab ${inspectorTab === "evidence" ? "active" : ""}`}
                    onClick={() => setInspectorTab("evidence")}
                  >
                    Execution &amp; Audit
                  </button>
                </div>

                {inspectorTab === "results" && (
                  hasResultsSection ? (
                    <div className="section">
                      <h3>Query Results &amp; Visualization ({queryDataSource})</h3>
                      <VisualizationPanel
                        formattedResult={activeTurn.formatted_result}
                        queryResult={activeTurn.query_result}
                        cubeMetadata={activeTurn.cube_metadata}
                        question={activeTurn.question}
                        onPin={handlePinActiveTurn}
                        isPinned={isCurrentTurnPinned}
                      />
                    </div>
                  ) : (
                    <div className="empty-note" style={{ padding: 20 }}>
                      No tabular or chart data was returned for this question. Check the{" "}
                      <strong>Ontology</strong> or <strong>Execution &amp; Audit</strong> tabs for details.
                    </div>
                  )
                )}

                {inspectorTab === "evidence" && (
                <>
                <div className="section">
                  <h3>Data Source Indicator</h3>
                  <div className="status-pills">
                    {(activeTurn.data_sources || []).map((ds) => (
                      <span key={ds} className="pill info">
                        {ds}
                      </span>
                    ))}
                    {(!activeTurn.data_sources || activeTurn.data_sources.length === 0) && (
                      <span className="empty-note">No backend data sources invoked.</span>
                    )}
                  </div>
                </div>

                {evidence && (
                  <div className="section">
                    <h3>Execution &amp; Ontology Evidence</h3>
                    <div className="evidence-grid">
                      <div className="item-box mono">
                        <strong>Cube Execution</strong>
                        <div>
                          Execution Status: {evidence.cube_execution_status || "not_invoked"}
                        </div>
                        {evidence.cube_execution_status === "metadata_only" ? (
                          <>
                            <div style={{ color: "#fbbf24" }}>
                              Metadata validated only (query_cube was not executed).
                            </div>
                            <div>
                              Requested Measures:{" "}
                              {(evidence.requested_cube_members?.measures || []).join(", ") || "none"}
                            </div>
                            <div>
                              Requested Dimensions:{" "}
                              {(evidence.requested_cube_members?.dimensions || []).join(", ") || "none"}
                            </div>
                            <div>Metadata Backend: {evidence.metadata_backend || "unknown"}</div>
                          </>
                        ) : (
                          <>
                            <div>Cubes: {(evidence.cubes || []).join(", ") || "none"}</div>
                            <div>Measures: {(evidence.measures || []).join(", ") || "none"}</div>
                            <div>Dimensions: {(evidence.dimensions || []).join(", ") || "none"}</div>
                            <div>
                              Filters:{" "}
                              {evidence.filters?.length
                                ? evidence.filters
                                    .map((f) => `${f.member} ${f.operator} ${JSON.stringify(f.values || [])}`)
                                    .join("; ")
                                : "none"}
                            </div>
                            <div>
                              Rows: {evidence.row_count ?? 0} | Source: {evidence.data_source || "none"}
                            </div>
                          </>
                        )}
                        {evidence.measure_grain && Object.keys(evidence.measure_grain).length > 0 && (
                          <div>
                            Measure Grain:{" "}
                            {Object.entries(evidence.measure_grain)
                              .map(([m, g]) => `${m}=${g}`)
                              .join("; ")}
                          </div>
                        )}
                        {evidence.grand_total_safe &&
                          Object.keys(evidence.grand_total_safe).length > 0 && (
                            <div>
                              Grand Total Safe:{" "}
                              {Object.entries(evidence.grand_total_safe)
                                .map(([m, ok]) => `${m}=${ok ? "yes" : "no"}`)
                                .join("; ")}
                            </div>
                          )}
                        {evidence.grand_totals &&
                          Object.values(evidence.grand_totals).some((v) => v !== null && v !== undefined) && (
                            <div>
                              Authoritative Totals:{" "}
                              {Object.entries(evidence.grand_totals)
                                .filter(([, v]) => v !== null && v !== undefined)
                                .map(([m, v]) => `${m}=${v}`)
                                .join("; ")}
                            </div>
                          )}
                        {evidence.metric_definitions &&
                          Object.keys(evidence.metric_definitions).length > 0 && (
                            <div>
                              Metric Definitions:{" "}
                              {Object.entries(evidence.metric_definitions)
                                .map(([m, d]) => `${m}: ${d}`)
                                .join(" | ")}
                            </div>
                          )}
                        {evidence.aggregation_warnings?.length > 0 && (
                          <div style={{ color: "#fbbf24" }}>
                            Aggregation Warning: {evidence.aggregation_warnings.join(" | ")}
                          </div>
                        )}
                        {evidence.calculated_defect_ratios?.length > 0 && (
                          <div>
                            Calculated Defect Ratios:{" "}
                            {evidence.calculated_defect_ratios
                              .map(
                                (r) =>
                                  `${r.label}: ${r.calculated_defect_ratio_pct ?? "—"}% (${r.defect_quantity}/${r.production_quantity})`
                              )
                              .join(" | ")}
                          </div>
                        )}
                      </div>
                      <div className="item-box mono">
                        <strong>Ontology Grounding</strong>
                        <div>
                          Active Ontology:{" "}
                          {evidence.active_ontology_name ||
                            activeTurn?.ontology_context?.active_ontology_name ||
                            "none"}
                          {evidence.active_ontology_id ? ` (${evidence.active_ontology_id})` : ""}
                          {evidence.active_ontology_version ? ` v${evidence.active_ontology_version}` : ""}
                        </div>
                        <div>
                          Matching Method: {evidence.matching_method || "tiered_sparql_resolution"} |{" "}
                          Matching Entities: {evidence.displayed_matches_count ?? ontMatches.length} of{" "}
                          {evidence.total_matches_available ?? ontMatches.length}
                          {evidence.results_truncated ? " (truncated)" : ""}
                        </div>
                        <div>
                          Ontology Tool: {evidence.ontology_tool_status || evidence.tool_execution_status || "not_invoked"} |{" "}
                          Ontology Validation: {evidence.ontology_validation_status || "unknown"} |{" "}
                          Cube Schema: {evidence.validation_status || "Unknown"}
                        </div>
                        <div>
                          Unique Relevant Entities:{" "}
                          {evidence.extracted_entities?.unique_entity_count ??
                            evidence.retrieval_result_count ??
                            ontMatches.length}{" "}
                          | Classes: {(evidence.extracted_entities?.ontology_classes || []).length} |{" "}
                          Named Individuals:{" "}
                          {(evidence.extracted_entities?.named_individuals || []).length}
                        </div>
                        <div>
                          Object-Property Triples: {evidence.object_property_triples_count ?? 0} |{" "}
                          Data-Property Assertions: {evidence.data_property_assertions_count ?? 0}
                        </div>
                        <div>
                          Total Retrieved Triples: {evidence.total_retrieved_triples ?? 0} |{" "}
                          Displayed Triples: {evidence.displayed_triples_count ?? 0} | Trace Edges:{" "}
                          {evidence.ontology_trace_count ?? 0}
                        </div>
                        <div>
                          SPARQL Queries:{" "}
                          {(evidence.sparql_queries_executed || []).join(", ") || "none"}
                        </div>
                        <div>Concepts: {(evidence.ontology_concepts || []).join(", ") || "none"}</div>
                        {evidence.extracted_entities?.sensors?.length > 0 && (
                          <div>Sensors: {evidence.extracted_entities.sensors.join(", ")}</div>
                        )}
                        {evidence.extracted_entities?.readings?.length > 0 && (
                          <div>Readings: {evidence.extracted_entities.readings.join(", ")}</div>
                        )}
                        {evidence.extracted_entities?.diagnostic_codes?.length > 0 && (
                          <div>
                            Diagnostic Codes: {evidence.extracted_entities.diagnostic_codes.join(", ")}
                          </div>
                        )}
                        {evidence.extracted_entities?.fault_hypotheses?.length > 0 && (
                          <div>
                            Hypotheses: {evidence.extracted_entities.fault_hypotheses.join(", ")}
                          </div>
                        )}
                        <div>
                          Object Props: {(evidence.object_properties || []).slice(0, 8).join(", ") || "none"}
                        </div>
                        <div>
                          Data Props: {(evidence.data_properties || []).slice(0, 8).join(", ") || "none"}
                        </div>
                      </div>
                    </div>
                  </div>
                )}
                </>
                )}

                {inspectorTab === "ontology" && (
                <>
                <div className="section">
                  <h3>Ontology Concepts Used ({ontMatches.length})</h3>
                  {ontMatches.length === 0 ? (
                    <div className="empty-note">No matching ontology concepts found.</div>
                  ) : (
                    <div className="item-list">
                      {ontMatches.slice(0, 6).map((m) => (
                        <div key={m.uri} className="item-box">
                          <div>
                            <strong>{m.label || m.name}</strong>{" "}
                            <span className="pill">{m.type}</span>{" "}
                            {m.match_type && <span className="pill info">{m.match_type}</span>}{" "}
                            {m.relevance_category && (
                              <span className="pill">{m.relevance_category}</span>
                            )}
                          </div>
                          <div className="mono">{m.uri}</div>
                          {m.match_explanation && (
                            <div className="mono" style={{ marginTop: 4 }}>
                              Match: {m.match_explanation}
                            </div>
                          )}
                          {m.comment && <div style={{ marginTop: 4 }}>{m.comment}</div>}
                          {m.data_properties && Object.keys(m.data_properties).length > 0 && (
                            <div className="mono" style={{ marginTop: 4 }}>
                              Data Properties:{" "}
                              {Object.entries(m.data_properties)
                                .slice(0, 6)
                                .map(([k, v]) => `${k}=${v}`)
                                .join(" | ")}
                            </div>
                          )}
                          {m.relationships?.length > 0 && (
                            <div className="mono" style={{ marginTop: 4 }}>
                              Relationships:{" "}
                              {m.relationships
                                .slice(0, 4)
                                .map(
                                  (r) =>
                                    `${r.predicate.split("#").pop()} -> ${r.target
                                      .split("#")
                                      .pop()}`
                                )
                                .join(" | ")}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {traceRows.length > 0 && (
                  <div className="section">
                    <h3>Cross-Domain Traceability ({traceRows.length} chain row(s))</h3>
                    <div className="item-list">
                      {traceRows.slice(0, 3).map((r, i) => (
                        <div key={i} className="item-box mono">
                          {Object.entries(r)
                            .filter(([, v]) => Boolean(v))
                            .map(([k, v]) => `${k}=${String(v).split("#").pop()}`)
                            .join(" • ")}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {traceRows.length === 0 && (evidence?.relationship_triples || []).length > 0 && (
                  <div className="section">
                    <h3>
                      Retrieved Ontology Triples ({evidence.displayed_triples_count ?? evidence.relationship_triples.length} of{" "}
                      {evidence.total_retrieved_triples ?? evidence.relationship_triples.length})
                    </h3>
                    <div className="item-list">
                      {evidence.relationship_triples.slice(0, 10).map((t, i) => (
                        <div key={i} className="item-box mono">
                          {t}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {(evidence?.scenario_evidence || []).length > 0 && (
                  <div className="section">
                    <h3>Scenario Evidence &amp; Missing Links ({evidence.scenario_evidence.length})</h3>
                    <div className="item-list">
                      {evidence.scenario_evidence.map((sc) => (
                        <div key={sc.scenario_id} className="item-box mono">
                          <div>
                            <strong>{sc.scenario_id}</strong> ({sc.literal_evidence_type})
                          </div>
                          <div>
                            Literals:{" "}
                            {Object.entries(sc.literal_properties || {})
                              .filter(([k]) => k !== "diagnosticDescription")
                              .map(([k, v]) => `${k}=${v}`)
                              .join(" | ") || "unavailable"}
                          </div>
                          <div>
                            Explicit RDF Links: {sc.explicit_relationship_count ?? 0}
                          </div>
                          {sc.derived_observations?.length > 0 && (
                            <div>
                              Derived Observation ({sc.derived_observation_type}):{" "}
                              {sc.derived_observations.join(" ")}
                            </div>
                          )}
                          {sc.missing_relationships?.length > 0 && (
                            <div>Missing Evidence: {sc.missing_relationships.join(" ")}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {(evidence?.hypothesis_evidence || []).length > 0 && (
                  <div className="section">
                    <h3>Fault Hypothesis Evidence Traceability ({evidence.hypothesis_evidence.length})</h3>
                    <div className="item-list">
                      {evidence.hypothesis_evidence.slice(0, 8).map((h) => (
                        <div key={h.hypothesis_id} className="item-box mono">
                          <div>
                            <strong>{h.hypothesis_id}</strong> | Source:{" "}
                            {h.evidence_source || "rdflib_sparql"}
                          </div>
                          <div>
                            Confidence: {h.confidence || "unavailable"} (
                            {h.confidence_interpretation ||
                              "Ontology-defined illustrative ranking score (0.0-1.0); not a statistical probability"}
                            ) | Severity: {h.severity || "unavailable"}
                          </div>
                          <div>
                            Inspection Status: {h.inspection_status || "unavailable"} | Root Cause Confirmed:{" "}
                            {h.root_cause_confirmed ? "Yes" : "No (requires physical inspection)"}
                          </div>
                          <div>
                            supportedBy: {(h.supporting_sensor_readings || ["unavailable"]).join("; ")}
                          </div>
                          <div>
                            requiresInspection:{" "}
                            {(h.requires_inspection_components || ["unavailable"]).join(", ")}
                          </div>
                          <div>
                            Diagnostic Code ({h.diagnostic_code_association_type || "unavailable"}):{" "}
                            {(h.diagnostic_codes || ["unavailable"]).join(", ")}
                          </div>
                          {h.missing_evidence?.length > 0 && (
                            <div>Missing Evidence: {h.missing_evidence.join("; ")}</div>
                          )}
                          <div>
                            RDF Triples:{" "}
                            {h.rdf_triples?.length
                              ? h.rdf_triples
                                  .slice(0, 4)
                                  .map((t) => `(${t.subject}, ${t.predicate}, ${t.object})`)
                                  .join(" | ")
                              : (h.triple_evidence || ["unavailable"]).slice(0, 4).join(" | ")}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                </>
                )}

                {inspectorTab === "evidence" && (
                <div className="section">
                  <h3>Cube Mapping &amp; Validation Status</h3>
                  {activeTurn.cube_metadata ? (
                    <div className="item-box">
                      <div>
                        <strong>Execution Backend:</strong>{" "}
                        {activeTurn.cube_metadata.execution_backend || "Unknown"} |{" "}
                        <strong>Valid:</strong> {String(activeTurn.cube_metadata.valid)} |{" "}
                        <strong>Schema Status:</strong>{" "}
                        {activeTurn.cube_metadata.cube_schema_validation_status || "Unknown"}
                      </div>
                      <div className="mono" style={{ marginTop: 4 }}>
                        Ontology Cubes:{" "}
                        {(activeTurn.cube_metadata.ontology_cubes || []).join(", ") || "Not available"}
                      </div>
                    </div>
                  ) : (
                    <div className="item-list">
                      {ontMatches
                        .filter((m) => m.cube_name)
                        .slice(0, 4)
                        .map((m) => (
                          <div key={m.uri} className="item-box">
                            <strong>Cube: {m.cube_name}</strong>{" "}
                            <span className="mono">
                              ({m.name}) — measures:{" "}
                              {Object.keys(m.cube_definition?.measures || {}).join(", ") || "none"} |
                              dimensions:{" "}
                              {Object.keys(m.cube_definition?.dimensions || {}).join(", ") || "none"}
                            </span>
                          </div>
                        ))}
                      {ontMatches.every((m) => !m.cube_name) && (
                        <div className="empty-note">No direct Cube mapping on matched concepts.</div>
                      )}
                    </div>
                  )}
                </div>
                )}
              </>
            )}
          </div>
        </section>
      </main>
      )}
        </div>
      </div>
      )}
    </div>
  );
}
