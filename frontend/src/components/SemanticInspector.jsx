import React, { useMemo, useState } from "react";
import VisualizationPanel from "./VisualizationPanel";

/**
 * Convert camelCase, snake_case, or qualified names into readable Title Case labels.
 */
function formatFieldLabel(raw) {
  if (!raw) return "";
  const clean = String(raw).split("#").pop().split(".").pop();
  return clean
    .replace(/_/g, " ")
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * Format a raw URI or identifier into a clean display label.
 */
function formatValueShort(val) {
  if (val === null || val === undefined) return "—";
  const str = String(val);
  if (str.includes("#")) return str.split("#").pop().replace(/_/g, " ");
  return str.replace(/_/g, " ");
}

/**
 * Determine pill tone class for common status/severity/relevance values.
 */
function getToneClass(value) {
  const v = String(value || "").toLowerCase();
  if (
    ["passed", "completed", "verified", "valid", "executed", "true", "yes", "high"].includes(v)
  ) {
    return "ok";
  }
  if (["major", "medium", "metadata_only", "warning", "partial"].includes(v)) {
    return "warn";
  }
  if (["critical", "failed", "invalid", "error", "false", "no"].includes(v)) {
    return "err";
  }
  return "info";
}

const TRACE_DOMAIN_GROUPS = [
  {
    id: "production",
    title: "Production & Plant",
    keys: [
      "batch",
      "batchNumber",
      "product",
      "productName",
      "line",
      "plant",
      "plantName",
      "country",
      "region",
      "productionCostAmount",
      "materialCostAmount",
    ],
  },
  {
    id: "quality",
    title: "Quality & Defect",
    keys: [
      "inspection",
      "inspectionID",
      "defect",
      "defectType",
      "defectSeverity",
      "defectRate",
      "component",
      "supplier",
    ],
  },
  {
    id: "validation",
    title: "ADAS Validation & Action",
    keys: [
      "feature",
      "validationTest",
      "testStatus",
      "failureMode",
      "correctiveAction",
    ],
  },
  {
    id: "commercial",
    title: "Commercial & Warranty",
    keys: [
      "customer",
      "purchaseOrder",
      "purchaseOrderID",
      "shipment",
      "revenueAmount",
      "warrantyClaim",
      "warrantyAmount",
    ],
  },
];

const BADGE_VALUE_KEYS = new Set([
  "defectSeverity",
  "testStatus",
  "productionStatus",
]);

function renderTraceValue(key, rawValue) {
  const str = String(rawValue);
  const short = str.includes("#") ? str.split("#").pop() : str;
  if (BADGE_VALUE_KEYS.has(key)) {
    return <span className={`pill ${getToneClass(short)}`}>{short}</span>;
  }
  if (
    (key.toLowerCase().includes("amount") || key.toLowerCase().includes("revenue")) &&
    !Number.isNaN(Number(short))
  ) {
    return (
      <span className="si-val-strong">
        {Number(short).toLocaleString(undefined, {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })}
      </span>
    );
  }
  return <span>{short.replace(/_/g, " ")}</span>;
}

export default function SemanticInspector({
  activeTurn,
  inspectorTab,
  setInspectorTab,
  schemaStatus,
  getSchemaPillClass,
  health,
  summary,
  cubes,
  ontMatches,
  traceRows,
  evidence,
  hasResultsSection,
  queryDataSource,
  handlePinActiveTurn,
  isCurrentTurnPinned,
}) {
  const [conceptSearch, setConceptSearch] = useState("");
  const [conceptTypeFilter, setConceptTypeFilter] = useState("ALL");
  const [showAllConcepts, setShowAllConcepts] = useState(false);
  const [showAllTraces, setShowAllTraces] = useState(false);

  const conceptTypes = useMemo(() => {
    const types = new Set();
    ontMatches.forEach((m) => {
      if (m.type) types.add(m.type);
    });
    return ["ALL", ...Array.from(types)];
  }, [ontMatches]);

  const filteredConcepts = useMemo(() => {
    const q = conceptSearch.trim().toLowerCase();
    return ontMatches.filter((m) => {
      if (conceptTypeFilter !== "ALL" && m.type !== conceptTypeFilter) return false;
      if (!q) return true;
      const hay = [
        m.label,
        m.name,
        m.type,
        m.comment,
        m.uri,
        ...Object.keys(m.data_properties || {}),
        ...Object.values(m.data_properties || {}),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [ontMatches, conceptSearch, conceptTypeFilter]);

  const visibleConcepts = showAllConcepts
    ? filteredConcepts
    : filteredConcepts.slice(0, 6);

  const visibleTraces = showAllTraces ? traceRows : traceRows.slice(0, 3);

  const activeOntName =
    evidence?.active_ontology_name ||
    activeTurn?.ontology_context?.active_ontology_name ||
    "None";
  const activeOntVersion = evidence?.active_ontology_version
    ? `v${evidence.active_ontology_version}`
    : "";

  return (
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
            <div className="si-section-head">
              <h3>Available Ontology Cubes</h3>
              <span className="pill info">
                Schema:{" "}
                {health?.cube_schema_validation_status ??
                  summary?.cube_catalog?.cube_schema_validation_status ??
                  "Unknown"}
              </span>
            </div>
            {cubes.length === 0 ? (
              <div className="empty-note">Cube catalog not available yet.</div>
            ) : (
              <div className="si-cube-grid">
                {cubes.map((c) => {
                  const def = summary.cube_catalog.cubes[c];
                  const mCount = Object.keys(def.measures || {}).length;
                  const dCount = Object.keys(def.dimensions || {}).length;
                  return (
                    <div key={c} className="si-cube-card">
                      <div className="si-cube-title">{c}</div>
                      <div className="si-cube-meta">
                        <span className="si-chip">{mCount} measures</span>
                        <span className="si-chip">{dCount} dimensions</span>
                      </div>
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

            {inspectorTab === "results" &&
              (hasResultsSection ? (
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
                  <strong>Ontology</strong> or <strong>Execution &amp; Audit</strong> tabs for
                  details.
                </div>
              ))}

            {inspectorTab === "ontology" && (
              <>
                <div className="section">
                  <div className="si-section-head">
                    <h3>Ontology Concepts Used ({ontMatches.length})</h3>
                    {filteredConcepts.length > 6 && (
                      <button
                        type="button"
                        className="si-link-btn"
                        onClick={() => setShowAllConcepts((v) => !v)}
                      >
                        {showAllConcepts
                          ? "Show top 6"
                          : `Show all (${filteredConcepts.length})`}
                      </button>
                    )}
                  </div>

                  {ontMatches.length > 0 && (
                    <div className="si-filter-bar">
                      <input
                        type="text"
                        className="si-search-input"
                        placeholder="Search concepts, properties, or descriptions..."
                        value={conceptSearch}
                        onChange={(e) => setConceptSearch(e.target.value)}
                      />
                      <div className="si-type-pills">
                        {conceptTypes.map((t) => (
                          <button
                            key={t}
                            type="button"
                            className={`si-filter-pill ${
                              conceptTypeFilter === t ? "active" : ""
                            }`}
                            onClick={() => setConceptTypeFilter(t)}
                          >
                            {t === "ALL" ? "All" : t}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {filteredConcepts.length === 0 ? (
                    <div className="empty-note">
                      {ontMatches.length === 0
                        ? "No matching ontology concepts found."
                        : "No concepts match your current filter."}
                    </div>
                  ) : (
                    <div className="si-card-list">
                      {visibleConcepts.map((m) => {
                        const dataProps = Object.entries(m.data_properties || {});
                        const rels = m.relationships || [];
                        return (
                          <div key={m.uri} className="si-concept-card">
                            <div className="si-concept-header">
                              <div className="si-concept-title">{m.label || m.name}</div>
                              <div className="si-badge-row">
                                {m.type && <span className="pill">{m.type}</span>}
                                {m.relevance_category && (
                                  <span className={`pill ${getToneClass(m.relevance_category)}`}>
                                    {m.relevance_category} relevance
                                  </span>
                                )}
                                {m.match_type && (
                                  <span className="pill info">{m.match_type.replace(/_/g, " ")}</span>
                                )}
                              </div>
                            </div>

                            {m.comment && <p className="si-concept-desc">{m.comment}</p>}

                            {dataProps.length > 0 && (
                              <div className="si-kv-grid">
                                {dataProps.slice(0, 6).map(([k, v]) => (
                                  <div key={k} className="si-kv-item">
                                    <span className="si-kv-label">{formatFieldLabel(k)}</span>
                                    <span className="si-kv-value">{String(v)}</span>
                                  </div>
                                ))}
                              </div>
                            )}

                            {rels.length > 0 && (
                              <div className="si-rel-block">
                                <span className="si-sub-label">Connections</span>
                                <div className="si-rel-list">
                                  {rels.slice(0, 6).map((r, idx) => (
                                    <span key={idx} className="si-rel-chip">
                                      <span className="si-rel-pred">
                                        {formatFieldLabel(r.predicate)}
                                      </span>
                                      <span className="si-rel-arrow">→</span>
                                      <span className="si-rel-target">
                                        {formatValueShort(r.target)}
                                      </span>
                                    </span>
                                  ))}
                                </div>
                              </div>
                            )}

                            <details className="si-tech-details">
                              <summary>Technical details (URI &amp; match reason)</summary>
                              <div className="si-tech-body">
                                <div>
                                  <strong>URI:</strong>{" "}
                                  <span className="si-uri">{m.uri}</span>
                                </div>
                                {m.match_explanation && (
                                  <div>
                                    <strong>Match:</strong> {m.match_explanation}
                                  </div>
                                )}
                              </div>
                            </details>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {traceRows.length > 0 && (
                  <div className="section">
                    <div className="si-section-head">
                      <h3>Cross-Domain Traceability ({traceRows.length} chain{traceRows.length === 1 ? "" : "s"})</h3>
                      {traceRows.length > 3 && (
                        <button
                          type="button"
                          className="si-link-btn"
                          onClick={() => setShowAllTraces((v) => !v)}
                        >
                          {showAllTraces ? "Show top 3" : `Show all (${traceRows.length})`}
                        </button>
                      )}
                    </div>
                    <div className="si-card-list">
                      {visibleTraces.map((row, idx) => {
                        const usedKeys = new Set();
                        const domainSections = TRACE_DOMAIN_GROUPS.map((grp) => {
                          const entries = grp.keys
                            .filter((k) => Boolean(row[k]))
                            .map((k) => {
                              usedKeys.add(k);
                              return [k, row[k]];
                            });
                          return { ...grp, entries };
                        }).filter((g) => g.entries.length > 0);

                        const otherEntries = Object.entries(row).filter(
                          ([k, v]) => Boolean(v) && !usedKeys.has(k)
                        );
                        if (otherEntries.length > 0) {
                          domainSections.push({
                            id: "other",
                            title: "Additional Context",
                            entries: otherEntries,
                          });
                        }

                        const headlineBatch = row.batchNumber || formatValueShort(row.batch);
                        const headlineProduct = row.productName || formatValueShort(row.product);
                        const headlineDefect = formatValueShort(row.defect);

                        return (
                          <div key={idx} className="si-trace-card">
                            <div className="si-trace-header">
                              <span className="si-trace-index">Chain #{idx + 1}</span>
                              <span className="si-trace-summary">
                                {[headlineBatch, headlineProduct, headlineDefect]
                                  .filter((x) => x && x !== "—")
                                  .join("  →  ")}
                              </span>
                            </div>

                            <div className="si-trace-domains">
                              {domainSections.map((sec) => (
                                <div key={sec.id} className={`si-domain-box si-domain-${sec.id}`}>
                                  <div className="si-domain-title">{sec.title}</div>
                                  <div className="si-domain-kv">
                                    {sec.entries.map(([k, v]) => (
                                      <div key={k} className="si-domain-row">
                                        <span className="si-domain-key">
                                          {formatFieldLabel(k)}
                                        </span>
                                        <span className="si-domain-val">
                                          {renderTraceValue(k, v)}
                                        </span>
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              ))}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {traceRows.length === 0 && (evidence?.relationship_triples || []).length > 0 && (
                  <div className="section">
                    <h3>
                      Retrieved Ontology Triples (
                      {evidence.displayed_triples_count ?? evidence.relationship_triples.length} of{" "}
                      {evidence.total_retrieved_triples ?? evidence.relationship_triples.length})
                    </h3>
                    <div className="si-triple-list">
                      {evidence.relationship_triples.slice(0, 12).map((t, i) => (
                        <div key={i} className="si-triple-row">
                          {t}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {(evidence?.scenario_evidence || []).length > 0 && (
                  <div className="section">
                    <h3>Scenario Evidence &amp; Missing Links ({evidence.scenario_evidence.length})</h3>
                    <div className="si-card-list">
                      {evidence.scenario_evidence.map((sc) => {
                        const literals = Object.entries(sc.literal_properties || {}).filter(
                          ([k]) => k !== "diagnosticDescription"
                        );
                        return (
                          <div key={sc.scenario_id} className="si-concept-card">
                            <div className="si-concept-header">
                              <div className="si-concept-title">{sc.scenario_id}</div>
                              <div className="si-badge-row">
                                <span className="pill info">{sc.literal_evidence_type}</span>
                                <span className="pill">
                                  RDF Links: {sc.explicit_relationship_count ?? 0}
                                </span>
                              </div>
                            </div>
                            {literals.length > 0 && (
                              <div className="si-kv-grid">
                                {literals.map(([k, v]) => (
                                  <div key={k} className="si-kv-item">
                                    <span className="si-kv-label">{formatFieldLabel(k)}</span>
                                    <span className="si-kv-value">{String(v)}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                            {sc.derived_observations?.length > 0 && (
                              <div className="si-callout info">
                                <strong>Derived Observation ({sc.derived_observation_type}):</strong>{" "}
                                {sc.derived_observations.join(" ")}
                              </div>
                            )}
                            {sc.missing_relationships?.length > 0 && (
                              <div className="si-callout warn">
                                <strong>Missing Evidence:</strong>{" "}
                                {sc.missing_relationships.join(" ")}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {(evidence?.hypothesis_evidence || []).length > 0 && (
                  <div className="section">
                    <h3>
                      Fault Hypothesis Traceability ({evidence.hypothesis_evidence.length})
                    </h3>
                    <div className="si-card-list">
                      {evidence.hypothesis_evidence.slice(0, 8).map((h) => (
                        <div key={h.hypothesis_id} className="si-concept-card">
                          <div className="si-concept-header">
                            <div className="si-concept-title">{h.hypothesis_id}</div>
                            <div className="si-badge-row">
                              {h.severity && (
                                <span className={`pill ${getToneClass(h.severity)}`}>
                                  Severity: {h.severity}
                                </span>
                              )}
                              <span
                                className={`pill ${
                                  h.root_cause_confirmed ? "ok" : "warn"
                                }`}
                              >
                                {h.root_cause_confirmed
                                  ? "Root Cause Confirmed"
                                  : "Requires Physical Inspection"}
                              </span>
                            </div>
                          </div>

                          <div className="si-kv-grid">
                            <div className="si-kv-item">
                              <span className="si-kv-label">Ranking Score</span>
                              <span className="si-kv-value">
                                {h.confidence || "unavailable"}
                              </span>
                            </div>
                            <div className="si-kv-item">
                              <span className="si-kv-label">Inspection Status</span>
                              <span className="si-kv-value">
                                {h.inspection_status || "unavailable"}
                              </span>
                            </div>
                            <div className="si-kv-item">
                              <span className="si-kv-label">Supporting Readings</span>
                              <span className="si-kv-value">
                                {(h.supporting_sensor_readings || ["unavailable"]).join(", ")}
                              </span>
                            </div>
                            <div className="si-kv-item">
                              <span className="si-kv-label">Requires Inspection</span>
                              <span className="si-kv-value">
                                {(h.requires_inspection_components || ["unavailable"]).join(", ")}
                              </span>
                            </div>
                            <div className="si-kv-item">
                              <span className="si-kv-label">
                                Diagnostic Codes ({h.diagnostic_code_association_type || "n/a"})
                              </span>
                              <span className="si-kv-value">
                                {(h.diagnostic_codes || ["unavailable"]).join(", ")}
                              </span>
                            </div>
                            <div className="si-kv-item">
                              <span className="si-kv-label">Evidence Source</span>
                              <span className="si-kv-value">
                                {h.evidence_source || "rdflib_sparql"}
                              </span>
                            </div>
                          </div>

                          {h.missing_evidence?.length > 0 && (
                            <div className="si-callout warn">
                              <strong>Missing Evidence:</strong> {h.missing_evidence.join("; ")}
                            </div>
                          )}

                          <details className="si-tech-details">
                            <summary>Supporting RDF triples &amp; score note</summary>
                            <div className="si-tech-body">
                              <div style={{ marginBottom: 4 }}>
                                <strong>Score Note:</strong>{" "}
                                {h.confidence_interpretation ||
                                  "Ontology-defined illustrative ranking score (0.0-1.0); not a statistical probability"}
                              </div>
                              <div>
                                <strong>RDF Triples:</strong>{" "}
                                {h.rdf_triples?.length
                                  ? h.rdf_triples
                                      .slice(0, 4)
                                      .map((t) => `(${t.subject}, ${t.predicate}, ${t.object})`)
                                      .join(" | ")
                                  : (h.triple_evidence || ["unavailable"]).slice(0, 4).join(" | ")}
                              </div>
                            </div>
                          </details>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}

            {inspectorTab === "evidence" && (
              <>
                {evidence && (
                  <div className="si-kpi-strip">
                    <div className="si-kpi-tile">
                      <span className="si-kpi-label">Execution Status</span>
                      <span
                        className={`pill ${getToneClass(
                          evidence.cube_execution_status || "not_invoked"
                        )}`}
                      >
                        {evidence.cube_execution_status || "not_invoked"}
                      </span>
                    </div>
                    <div className="si-kpi-tile">
                      <span className="si-kpi-label">Rows Returned</span>
                      <strong className="si-kpi-num">{evidence.row_count ?? 0}</strong>
                      <span className="si-kpi-sub">{evidence.data_source || "none"}</span>
                    </div>
                    <div className="si-kpi-tile">
                      <span className="si-kpi-label">Ontology Entities</span>
                      <strong className="si-kpi-num">
                        {evidence.displayed_matches_count ?? ontMatches.length} /{" "}
                        {evidence.total_matches_available ?? ontMatches.length}
                      </strong>
                      <span className="si-kpi-sub">
                        {evidence.total_retrieved_triples ?? 0} triples retrieved
                      </span>
                    </div>
                    <div className="si-kpi-tile">
                      <span className="si-kpi-label">Active Ontology</span>
                      <strong className="si-kpi-text" title={activeOntName}>
                        {activeOntName}
                      </strong>
                      <span className="si-kpi-sub">{activeOntVersion || "active"}</span>
                    </div>
                  </div>
                )}

                <div className="section">
                  <h3>Data Sources Invoked</h3>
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
                    <h3>Execution &amp; Ontology Audit</h3>
                    <div className="si-audit-stack">
                      <div className="si-audit-card">
                        <div className="si-audit-title">Cube Query Execution</div>
                        <div className="si-audit-rows">
                          {evidence.cube_execution_status === "metadata_only" ? (
                            <>
                              <div className="si-callout warn">
                                Metadata validated only (query_cube was not executed).
                              </div>
                              <div className="si-audit-row">
                                <span>Requested Measures</span>
                                <span>
                                  {(evidence.requested_cube_members?.measures || []).join(", ") ||
                                    "none"}
                                </span>
                              </div>
                              <div className="si-audit-row">
                                <span>Requested Dimensions</span>
                                <span>
                                  {(evidence.requested_cube_members?.dimensions || []).join(", ") ||
                                    "none"}
                                </span>
                              </div>
                              <div className="si-audit-row">
                                <span>Metadata Backend</span>
                                <span>{evidence.metadata_backend || "unknown"}</span>
                              </div>
                            </>
                          ) : (
                            <>
                              <div className="si-audit-row">
                                <span>Cubes Queried</span>
                                <span className="si-pill-wrap">
                                  {(evidence.cubes || []).length > 0
                                    ? evidence.cubes.map((c) => (
                                        <span key={c} className="si-chip">
                                          {c}
                                        </span>
                                      ))
                                    : "none"}
                                </span>
                              </div>
                              <div className="si-audit-row">
                                <span>Measures</span>
                                <span>{(evidence.measures || []).join(", ") || "none"}</span>
                              </div>
                              <div className="si-audit-row">
                                <span>Dimensions</span>
                                <span>{(evidence.dimensions || []).join(", ") || "none"}</span>
                              </div>
                              <div className="si-audit-row">
                                <span>Filters</span>
                                <span>
                                  {evidence.filters?.length
                                    ? evidence.filters
                                        .map(
                                          (f) =>
                                            `${f.member} ${f.operator} ${JSON.stringify(
                                              f.values || []
                                            )}`
                                        )
                                        .join("; ")
                                    : "none"}
                                </span>
                              </div>
                            </>
                          )}

                          {evidence.measure_grain &&
                            Object.keys(evidence.measure_grain).length > 0 && (
                              <div className="si-audit-row">
                                <span>Measure Grain</span>
                                <span>
                                  {Object.entries(evidence.measure_grain)
                                    .map(([m, g]) => `${m} = ${g}`)
                                    .join("; ")}
                                </span>
                              </div>
                            )}

                          {evidence.grand_total_safe &&
                            Object.keys(evidence.grand_total_safe).length > 0 && (
                              <div className="si-audit-row">
                                <span>Grand Total Safe</span>
                                <span className="si-pill-wrap">
                                  {Object.entries(evidence.grand_total_safe).map(([m, ok]) => (
                                    <span key={m} className={`pill ${ok ? "ok" : "warn"}`}>
                                      {m}: {ok ? "yes" : "no"}
                                    </span>
                                  ))}
                                </span>
                              </div>
                            )}

                          {evidence.grand_totals &&
                            Object.values(evidence.grand_totals).some(
                              (v) => v !== null && v !== undefined
                            ) && (
                              <div className="si-audit-row">
                                <span>Authoritative Totals</span>
                                <span className="si-val-strong">
                                  {Object.entries(evidence.grand_totals)
                                    .filter(([, v]) => v !== null && v !== undefined)
                                    .map(([m, v]) => `${m} = ${v}`)
                                    .join("; ")}
                                </span>
                              </div>
                            )}

                          {evidence.metric_definitions &&
                            Object.keys(evidence.metric_definitions).length > 0 && (
                              <div className="si-audit-row">
                                <span>Metric Definitions</span>
                                <span>
                                  {Object.entries(evidence.metric_definitions)
                                    .map(([m, d]) => `${m}: ${d}`)
                                    .join(" | ")}
                                </span>
                              </div>
                            )}

                          {evidence.calculated_defect_ratios?.length > 0 && (
                            <div className="si-audit-row">
                              <span>Defect Ratios</span>
                              <span>
                                {evidence.calculated_defect_ratios
                                  .map(
                                    (r) =>
                                      `${r.label}: ${r.calculated_defect_ratio_pct ?? "—"}% (${r.defect_quantity}/${r.production_quantity})`
                                  )
                                  .join(" | ")}
                              </span>
                            </div>
                          )}

                          {evidence.aggregation_warnings?.length > 0 && (
                            <div className="si-callout warn">
                              <strong>Aggregation Warning:</strong>{" "}
                              {evidence.aggregation_warnings.join(" | ")}
                            </div>
                          )}
                        </div>
                      </div>

                      <div className="si-audit-card">
                        <div className="si-audit-title">Ontology Grounding &amp; Graph Stats</div>
                        <div className="si-audit-rows">
                          <div className="si-audit-row">
                            <span>Validation Status</span>
                            <span className="si-pill-wrap">
                              <span
                                className={`pill ${getToneClass(
                                  evidence.ontology_tool_status || evidence.tool_execution_status
                                )}`}
                              >
                                Tool:{" "}
                                {evidence.ontology_tool_status ||
                                  evidence.tool_execution_status ||
                                  "not_invoked"}
                              </span>
                              <span
                                className={`pill ${getToneClass(
                                  evidence.ontology_validation_status
                                )}`}
                              >
                                Ontology: {evidence.ontology_validation_status || "unknown"}
                              </span>
                              <span className={`pill ${getToneClass(evidence.validation_status)}`}>
                                Cube Schema: {evidence.validation_status || "Unknown"}
                              </span>
                            </span>
                          </div>
                          <div className="si-audit-row">
                            <span>Matching Method</span>
                            <span>
                              {evidence.matching_method || "tiered_sparql_resolution"}
                              {evidence.results_truncated ? " (truncated)" : ""}
                            </span>
                          </div>
                          <div className="si-audit-row">
                            <span>Entity Breakdown</span>
                            <span>
                              {evidence.extracted_entities?.unique_entity_count ??
                                evidence.retrieval_result_count ??
                                ontMatches.length}{" "}
                              unique • {(evidence.extracted_entities?.ontology_classes || []).length}{" "}
                              classes •{" "}
                              {(evidence.extracted_entities?.named_individuals || []).length}{" "}
                              individuals
                            </span>
                          </div>
                          <div className="si-audit-row">
                            <span>Triples &amp; Trace</span>
                            <span>
                              {evidence.object_property_triples_count ?? 0} object triples •{" "}
                              {evidence.data_property_assertions_count ?? 0} data assertions •{" "}
                              {evidence.ontology_trace_count ?? 0} trace edges
                            </span>
                          </div>
                        </div>

                        <details className="si-tech-details" style={{ marginTop: 10 }}>
                          <summary>
                            Technical provenance (SPARQL queries, concepts &amp; properties)
                          </summary>
                          <div className="si-tech-body">
                            <div className="si-tech-group">
                              <strong>SPARQL Queries Executed:</strong>
                              <div className="si-pill-wrap">
                                {(evidence.sparql_queries_executed || []).length > 0
                                  ? evidence.sparql_queries_executed.map((q) => (
                                      <span key={q} className="si-chip">
                                        {q}
                                      </span>
                                    ))
                                  : "none"}
                              </div>
                            </div>

                            <div className="si-tech-group">
                              <strong>Concepts:</strong>
                              <div className="si-pill-wrap">
                                {(evidence.ontology_concepts || []).length > 0
                                  ? evidence.ontology_concepts.map((c) => (
                                      <span key={c} className="si-chip">
                                        {c}
                                      </span>
                                    ))
                                  : "none"}
                              </div>
                            </div>

                            {evidence.extracted_entities?.sensors?.length > 0 && (
                              <div>
                                <strong>Sensors:</strong>{" "}
                                {evidence.extracted_entities.sensors.join(", ")}
                              </div>
                            )}
                            {evidence.extracted_entities?.readings?.length > 0 && (
                              <div>
                                <strong>Readings:</strong>{" "}
                                {evidence.extracted_entities.readings.join(", ")}
                              </div>
                            )}
                            {evidence.extracted_entities?.diagnostic_codes?.length > 0 && (
                              <div>
                                <strong>Diagnostic Codes:</strong>{" "}
                                {evidence.extracted_entities.diagnostic_codes.join(", ")}
                              </div>
                            )}
                            {evidence.extracted_entities?.fault_hypotheses?.length > 0 && (
                              <div>
                                <strong>Hypotheses:</strong>{" "}
                                {evidence.extracted_entities.fault_hypotheses.join(", ")}
                              </div>
                            )}

                            <div className="si-tech-group">
                              <strong>Object Properties:</strong>
                              <div className="si-pill-wrap">
                                {(evidence.object_properties || []).slice(0, 8).length > 0
                                  ? evidence.object_properties.slice(0, 8).map((p) => (
                                      <span key={p} className="si-chip">
                                        {p}
                                      </span>
                                    ))
                                  : "none"}
                              </div>
                            </div>

                            <div className="si-tech-group">
                              <strong>Data Properties:</strong>
                              <div className="si-pill-wrap">
                                {(evidence.data_properties || []).slice(0, 8).length > 0
                                  ? evidence.data_properties.slice(0, 8).map((p) => (
                                      <span key={p} className="si-chip">
                                        {p}
                                      </span>
                                    ))
                                  : "none"}
                              </div>
                            </div>
                          </div>
                        </details>
                      </div>
                    </div>
                  </div>
                )}

                <div className="section">
                  <h3>Cube Mapping &amp; Validation Status</h3>
                  {activeTurn.cube_metadata ? (
                    <div className="si-audit-card">
                      <div className="si-badge-row" style={{ marginBottom: 10 }}>
                        <span className="pill info">
                          Backend: {activeTurn.cube_metadata.execution_backend || "Unknown"}
                        </span>
                        <span
                          className={`pill ${getToneClass(
                            String(activeTurn.cube_metadata.valid)
                          )}`}
                        >
                          Valid: {String(activeTurn.cube_metadata.valid)}
                        </span>
                        <span
                          className={`pill ${getToneClass(
                            activeTurn.cube_metadata.cube_schema_validation_status
                          )}`}
                        >
                          Schema:{" "}
                          {activeTurn.cube_metadata.cube_schema_validation_status || "Unknown"}
                        </span>
                      </div>
                      <div className="si-sub-label">Ontology Cubes</div>
                      <div className="si-pill-wrap" style={{ marginTop: 6 }}>
                        {(activeTurn.cube_metadata.ontology_cubes || []).length > 0 ? (
                          activeTurn.cube_metadata.ontology_cubes.map((cube) => (
                            <span key={cube} className="si-chip">
                              {cube}
                            </span>
                          ))
                        ) : (
                          <span className="empty-note">Not available</span>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="si-card-list">
                      {ontMatches
                        .filter((m) => m.cube_name)
                        .slice(0, 4)
                        .map((m) => (
                          <div key={m.uri} className="si-concept-card">
                            <div className="si-concept-header">
                              <div className="si-concept-title">Cube: {m.cube_name}</div>
                              <span className="pill info">{m.name}</span>
                            </div>
                            <div className="si-kv-grid">
                              <div className="si-kv-item">
                                <span className="si-kv-label">Measures</span>
                                <span className="si-kv-value">
                                  {Object.keys(m.cube_definition?.measures || {}).join(", ") ||
                                    "none"}
                                </span>
                              </div>
                              <div className="si-kv-item">
                                <span className="si-kv-label">Dimensions</span>
                                <span className="si-kv-value">
                                  {Object.keys(m.cube_definition?.dimensions || {}).join(", ") ||
                                    "none"}
                                </span>
                              </div>
                            </div>
                          </div>
                        ))}
                      {ontMatches.every((m) => !m.cube_name) && (
                        <div className="empty-note">No direct Cube mapping on matched concepts.</div>
                      )}
                    </div>
                  )}
                </div>
              </>
            )}
          </>
        )}
      </div>
    </section>
  );
}
