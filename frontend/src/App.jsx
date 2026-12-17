import React, { useEffect, useRef, useState } from "react";
import TransparencyHeader from "./components/TransparencyHeader.jsx";
import SemanticInspector from "./components/SemanticInspector.jsx";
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

        <SemanticInspector
          activeTurn={activeTurn}
          inspectorTab={inspectorTab}
          setInspectorTab={setInspectorTab}
          schemaStatus={schemaStatus}
          getSchemaPillClass={getSchemaPillClass}
          health={health}
          summary={summary}
          cubes={cubes}
          ontMatches={ontMatches}
          traceRows={traceRows}
          evidence={evidence}
          hasResultsSection={hasResultsSection}
          queryDataSource={queryDataSource}
          handlePinActiveTurn={handlePinActiveTurn}
          isCurrentTurnPinned={isCurrentTurnPinned}
        />
      </main>
      )}
        </div>
      </div>
      )}
    </div>
  );
}
