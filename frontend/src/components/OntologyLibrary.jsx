import React, { useEffect, useState } from "react";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const ACCEPTED_EXTS = ".ttl,.turtle,.owl,.rdf,.xml,.jsonld,.json";

function formatTimestamp(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function sourceLabel(sourceType) {
  if (sourceType === "default") return "Default";
  if (sourceType === "studio_sync") return "Studio Sync";
  if (sourceType === "manual_upload") return "Manual Upload";
  return sourceType || "Unknown";
}

export default function OntologyLibrary({ authStatus, onOntologyChanged }) {
  const [library, setLibrary] = useState(null);
  const [activeInfo, setActiveInfo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionMsg, setActionMsg] = useState(null);

  // Activation confirmation state
  const [pendingActivation, setPendingActivation] = useState(null);
  const [checkingActivation, setCheckingActivation] = useState(false);
  const [activatingId, setActivatingId] = useState(null);

  // Manual import state
  const [showImport, setShowImport] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [ontName, setOntName] = useState("");
  const [ontDesc, setOntDesc] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadResult, setUploadResult] = useState(null);
  const [uploadError, setUploadError] = useState(null);

  // Details / Preview / Versions state
  const [selectedId, setSelectedId] = useState(null);
  const [details, setDetails] = useState(null);
  const [preview, setPreview] = useState(null);
  const [versions, setVersions] = useState([]);
  const [loadingDetails, setLoadingDetails] = useState(false);

  async function fetchLibrary() {
    setLoading(true);
    setError(null);
    try {
      const [resp, actResp] = await Promise.all([
        fetch("/api/ontologies", { credentials: "include" }),
        fetch("/api/ontologies/active", { credentials: "include" }),
      ]);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setLibrary(data);
      if (actResp.ok) {
        setActiveInfo(await actResp.json());
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function startActivationCheck(item) {
    setActionMsg(null);
    setCheckingActivation(true);
    try {
      const resp = await fetch(
        `/api/ontologies/${encodeURIComponent(item.ontology_id)}/activation-check`,
        { credentials: "include" }
      );
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Activation check failed (HTTP ${resp.status})`);
      setPendingActivation(data);
    } catch (err) {
      setActionMsg({ tone: "err", text: err.message });
    } finally {
      setCheckingActivation(false);
    }
  }

  async function confirmActivation() {
    if (!pendingActivation || activatingId) return;
    const targetId = pendingActivation.ontology_id;
    setActivatingId(targetId);
    setActionMsg(null);
    try {
      const headers = {};
      if (authStatus?.csrf_token) headers["X-CSRF-Token"] = authStatus.csrf_token;
      const resp = await fetch(
        `/api/ontologies/${encodeURIComponent(targetId)}/activate`,
        { method: "POST", credentials: "include", headers }
      );
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Activation failed (HTTP ${resp.status})`);
      setPendingActivation(null);
      setActionMsg({
        tone: "ok",
        text: `Activated "${data.ontology_name}" (v${data.version}, ${data.triple_count} triples).`,
      });
      await fetchLibrary();
      onOntologyChanged?.();
    } catch (err) {
      setActionMsg({ tone: "err", text: err.message });
    } finally {
      setActivatingId(null);
    }
  }

  async function handleSwitchBackToDefault() {
    if (activatingId) return;
    setActivatingId("default-automotive");
    setActionMsg(null);
    try {
      const headers = {};
      if (authStatus?.csrf_token) headers["X-CSRF-Token"] = authStatus.csrf_token;
      const resp = await fetch("/api/ontologies/deactivate", {
        method: "POST",
        credentials: "include",
        headers,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Rollback failed (HTTP ${resp.status})`);
      setPendingActivation(null);
      setActionMsg({
        tone: "ok",
        text: `Switched back to default ontology "${data.ontology_name}".`,
      });
      await fetchLibrary();
      onOntologyChanged?.();
    } catch (err) {
      setActionMsg({ tone: "err", text: err.message });
    } finally {
      setActivatingId(null);
    }
  }

  useEffect(() => {
    fetchLibrary();
  }, []);

  async function inspectOntology(ontologyId) {
    setSelectedId(ontologyId);
    setLoadingDetails(true);
    setActionMsg(null);
    try {
      const [rDet, rPrev, rVer] = await Promise.all([
        fetch(`/api/ontologies/${encodeURIComponent(ontologyId)}`, { credentials: "include" }),
        fetch(`/api/ontologies/${encodeURIComponent(ontologyId)}/preview`, { credentials: "include" }),
        fetch(`/api/ontologies/${encodeURIComponent(ontologyId)}/versions`, { credentials: "include" }),
      ]);
      const [dDet, dPrev, dVer] = await Promise.all([rDet.json(), rPrev.json(), rVer.json()]);
      if (!rDet.ok) throw new Error(dDet.detail || "Failed loading details");
      setDetails(dDet);
      setPreview(rPrev.ok ? dPrev : null);
      setVersions(Array.isArray(dVer) ? dVer : []);
    } catch (err) {
      setActionMsg({ tone: "err", text: err.message });
    } finally {
      setLoadingDetails(false);
    }
  }

  async function handleUploadSubmit(e) {
    e.preventDefault();
    setUploadError(null);
    setUploadResult(null);
    if (!selectedFile) {
      setUploadError("Please select an ontology file (.ttl, .owl, .rdf, .xml, .jsonld).");
      return;
    }
    if (selectedFile.size === 0) {
      setUploadError("Selected file is empty.");
      return;
    }
    if (selectedFile.size > MAX_UPLOAD_BYTES) {
      setUploadError(`File exceeds 5 MB limit (${selectedFile.size} bytes).`);
      return;
    }

    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", selectedFile);
      if (ontName.trim()) form.append("ontology_name", ontName.trim());
      if (ontDesc.trim()) form.append("description", ontDesc.trim());

      const headers = {};
      if (authStatus?.csrf_token) {
        headers["X-CSRF-Token"] = authStatus.csrf_token;
      }

      const resp = await fetch("/api/ontologies/import", {
        method: "POST",
        credentials: "include",
        headers,
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Upload failed (HTTP ${resp.status})`);
      setUploadResult(data);
      setSelectedFile(null);
      setOntName("");
      setOntDesc("");
      await fetchLibrary();
      await inspectOntology(data.ontology_id);
    } catch (err) {
      setUploadError(err.message);
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(item) {
    if (item.is_protected || item.is_active) return;
    if (!window.confirm(`Delete imported ontology "${item.ontology_name}"?`)) return;
    setActionMsg(null);
    try {
      const headers = {};
      if (authStatus?.csrf_token) headers["X-CSRF-Token"] = authStatus.csrf_token;
      const resp = await fetch(`/api/ontologies/${encodeURIComponent(item.ontology_id)}`, {
        method: "DELETE",
        credentials: "include",
        headers,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Delete failed (HTTP ${resp.status})`);
      setActionMsg({ tone: "ok", text: `Deleted ontology "${item.ontology_name}".` });
      if (selectedId === item.ontology_id) {
        setSelectedId(null);
        setDetails(null);
        setPreview(null);
        setVersions([]);
      }
      await fetchLibrary();
    } catch (err) {
      setActionMsg({ tone: "err", text: err.message });
    }
  }

  const ontologies = library?.ontologies || [];

  return (
    <div className="lib-shell">
      <div className="lib-kpi-grid">
        <div className="card lib-kpi-card">
          <div className="muted">Total Ontologies</div>
          <div className="lib-kpi-val">{library ? library.total_ontologies : "—"}</div>
        </div>
        <div className="card lib-kpi-card">
          <div className="muted">Active Ontology</div>
          <div className="lib-kpi-val mono">{library ? library.active_ontology_id : "—"}</div>
        </div>
        <div className="card lib-kpi-card">
          <div className="muted">Imported / Synced</div>
          <div className="lib-kpi-val">{library ? library.imported_count : "—"}</div>
        </div>
        <div className="card lib-kpi-card">
          <div className="muted">Studio Sync Status</div>
          <div className="lib-kpi-val">
            <span className={`pill ${library?.latest_sync_status === "synced" ? "ok" : "info"}`}>
              {library ? library.latest_sync_status : "—"}
            </span>
          </div>
          {library?.latest_sync_at && (
            <div className="muted" style={{ fontSize: "0.72rem", marginTop: 4 }}>
              Last sync: {formatTimestamp(library.latest_sync_at)}
            </div>
          )}
        </div>
      </div>

      <section className="card">
        <div className="card-header">
          <h2>Ontology Library</h2>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn secondary" onClick={fetchLibrary} disabled={loading}>
              Refresh
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setShowImport((v) => !v);
                setUploadError(null);
                setUploadResult(null);
              }}
            >
              {showImport ? "Close Import" : "Import Ontology"}
            </button>
          </div>
        </div>

        {showImport && (
          <form className="lib-import-panel" onSubmit={handleUploadSubmit}>
            <div className="lib-import-header">
              <strong>Manual Ontology Import</strong>
              <span className="muted">
                Supported: .ttl, .turtle, .owl, .rdf, .xml (RDF/XML), .jsonld (JSON-LD only). Max 5 MB.
              </span>
            </div>
            <div className="lib-import-fields">
              <input
                type="file"
                accept={ACCEPTED_EXTS}
                onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              />
              <input
                type="text"
                placeholder="Ontology Name (optional)"
                value={ontName}
                onChange={(e) => setOntName(e.target.value)}
              />
              <input
                type="text"
                placeholder="Description (optional)"
                value={ontDesc}
                onChange={(e) => setOntDesc(e.target.value)}
              />
              <button type="submit" className="btn" disabled={uploading}>
                {uploading ? "Validating & Importing..." : "Upload & Validate"}
              </button>
            </div>
            {uploadError && <div className="banner err">{uploadError}</div>}
            {uploadResult && (
              <div className="banner ok">
                <strong>{uploadResult.status === "duplicate_no_change" ? "Already exists (no changes):" : "Imported:"}</strong>{" "}
                {uploadResult.ontology_name} (v{uploadResult.version}) — {uploadResult.triple_count} triples,{" "}
                {uploadResult.class_count} classes, {uploadResult.individual_count} individuals.{" "}
                <span className="muted">(Inactive by default; default ontology preserved.)</span>
              </div>
            )}
          </form>
        )}

        {error && <div className="banner err" style={{ margin: 12 }}>{error}</div>}
        {actionMsg && (
          <div className={`banner ${actionMsg.tone === "err" ? "err" : "ok"}`} style={{ margin: 12 }}>
            {actionMsg.text}
          </div>
        )}

        {activeInfo && (
          <div className="item-box" style={{ margin: "12px 12px 0", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <div>
              <strong>Current Active Knowledge Graph:</strong> {activeInfo.ontology_name}{" "}
              <span className="mono">({activeInfo.ontology_id} • v{activeInfo.version} • {activeInfo.triple_count} triples)</span>{" "}
              <span className={`pill ${activeInfo.cube_compatible ? "ok" : "warn"}`}>
                {activeInfo.cube_compatible ? "Cube Compatible" : "Ontology-only"}
              </span>
            </div>
            {!activeInfo.is_default && (
              <button
                type="button"
                className="btn secondary btn-xs"
                disabled={Boolean(activatingId)}
                onClick={handleSwitchBackToDefault}
              >
                {activatingId === "default-automotive" ? "Restoring..." : "Switch Back to Default"}
              </button>
            )}
          </div>
        )}

        {pendingActivation && (
          <div className="lib-import-panel" role="dialog" aria-label="Confirm Ontology Activation">
            <div className="lib-import-header">
              <strong>Confirm Ontology Activation: {pendingActivation.ontology_name}</strong>
              <span className="mono">v{pendingActivation.version} • {pendingActivation.triple_count} triples</span>
            </div>
            <div className={pendingActivation.cube_compatible ? "banner ok" : "banner warn"}>
              <strong>Compatibility Preview:</strong> {pendingActivation.cube_compatibility_notes}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn"
                disabled={Boolean(activatingId)}
                onClick={confirmActivation}
              >
                {activatingId ? "Activating..." : "Confirm Activation"}
              </button>
              <button
                type="button"
                className="btn secondary"
                disabled={Boolean(activatingId)}
                onClick={() => setPendingActivation(null)}
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="table-wrap" style={{ padding: 12 }}>
          {loading ? (
            <div className="empty-note">Loading ontology library...</div>
          ) : (
            <table className="lib-table">
              <thead>
                <tr>
                  <th>Ontology</th>
                  <th>Source</th>
                  <th>Format</th>
                  <th>Version</th>
                  <th>Stats (T / C / I)</th>
                  <th>Cube Mapping</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {ontologies.map((item) => (
                  <tr key={item.ontology_id} className={selectedId === item.ontology_id ? "lib-row-selected" : ""}>
                    <td>
                      <div><strong>{item.ontology_name}</strong></div>
                      <div className="mono">{item.ontology_iri || item.ontology_id}</div>
                    </td>
                    <td>
                      <span className={`pill ${item.source_type === "studio_sync" ? "ok" : "info"}`}>
                        {sourceLabel(item.source_type)}
                      </span>
                    </td>
                    <td className="mono">{item.original_format}</td>
                    <td className="mono">v{item.version}</td>
                    <td className="mono">
                      {item.triple_count} / {item.class_count} / {item.individual_count}
                    </td>
                    <td>
                      <span className={`pill ${item.cube_compatible ? "ok" : "warn"}`}>
                        {item.cube_compatible ? "Compatible" : "Ontology-only"}
                      </span>
                    </td>
                    <td>
                      <span className={`pill ${item.is_active ? "ok" : "warn"}`}>
                        {item.is_active ? "Active" : "Inactive"}
                      </span>
                      {item.is_protected && (
                        <span className="pill info" style={{ marginLeft: 4 }}>Protected</span>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 6 }}>
                        <button
                          type="button"
                          className="btn secondary btn-xs"
                          onClick={() => inspectOntology(item.ontology_id)}
                        >
                          Inspect
                        </button>
                        <a
                          className="btn secondary btn-xs"
                          href={`/api/ontologies/${encodeURIComponent(item.ontology_id)}/download`}
                          download={item.original_filename}
                        >
                          Download
                        </a>
                        {!item.is_active && (
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={checkingActivation || Boolean(activatingId)}
                            onClick={() => startActivationCheck(item)}
                          >
                            {checkingActivation ? "Checking..." : "Activate"}
                          </button>
                        )}
                        {!item.is_protected && !item.is_active && (
                          <button
                            type="button"
                            className="btn secondary btn-xs"
                            onClick={() => handleDelete(item)}
                          >
                            Delete
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>

      {selectedId && (
        <section className="card">
          <div className="card-header">
            <h2>Ontology Details &amp; Preview: {details?.ontology_name || selectedId}</h2>
            <button type="button" className="btn secondary" onClick={() => setSelectedId(null)}>
              Close
            </button>
          </div>
          <div className="lib-details-body">
            {loadingDetails ? (
              <div className="empty-note">Loading ontology details and RDF preview...</div>
            ) : details ? (
              <>
                <div className="item-box">
                  <div>
                    <strong>IRI:</strong> <span className="mono">{details.ontology_iri || "—"}</span>
                  </div>
                  <div>
                    <strong>Source:</strong> {sourceLabel(details.source_type)}
                    {details.source_project_id ? ` (Project: ${details.source_project_id})` : ""} |{" "}
                    <strong>Version:</strong> v{details.version} |{" "}
                    <strong>SHA-256:</strong> <span className="mono">{details.checksum_sha256}</span>
                  </div>
                  <div>
                    <strong>Cube Compatibility:</strong> {details.cube_compatibility_notes}
                  </div>
                </div>

                {preview && (
                  <div className="lib-preview-grid">
                    <div className="item-box">
                      <strong>Classes ({preview.class_count})</strong>
                      <div className="lib-pill-list">
                        {preview.classes.slice(0, 18).map((c) => (
                          <span key={c.uri} className="pill info">{c.label || c.name}</span>
                        ))}
                      </div>
                    </div>
                    <div className="item-box">
                      <strong>Individuals ({preview.individual_count})</strong>
                      <div className="lib-pill-list">
                        {preview.individuals.slice(0, 18).map((ind) => (
                          <span key={ind.uri} className="pill info">{ind.label || ind.name}</span>
                        ))}
                      </div>
                    </div>
                    <div className="item-box">
                      <strong>Object Properties ({preview.object_property_count})</strong>
                      <div className="lib-pill-list">
                        {preview.object_properties.slice(0, 18).map((p) => (
                          <span key={p.uri} className="pill info">{p.label || p.name}</span>
                        ))}
                      </div>
                    </div>
                    <div className="item-box">
                      <strong>Datatype Properties ({preview.datatype_property_count})</strong>
                      <div className="lib-pill-list">
                        {preview.datatype_properties.slice(0, 18).map((p) => (
                          <span key={p.uri} className="pill info">{p.label || p.name}</span>
                        ))}
                      </div>
                    </div>
                  </div>
                )}

                <div className="section">
                  <h3>Version History ({versions.length})</h3>
                  <div className="table-wrap">
                    <table className="lib-table">
                      <thead>
                        <tr>
                          <th>Version</th>
                          <th>Filename</th>
                          <th>Format</th>
                          <th>Triples</th>
                          <th>Checksum</th>
                          <th>Created</th>
                        </tr>
                      </thead>
                      <tbody>
                        {versions.map((v) => (
                          <tr key={v.version}>
                            <td className="mono">v{v.version}</td>
                            <td className="mono">{v.original_filename}</td>
                            <td className="mono">{v.original_format}</td>
                            <td className="mono">{v.triple_count}</td>
                            <td className="mono">{v.checksum_sha256.slice(0, 16)}...</td>
                            <td>{formatTimestamp(v.created_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            ) : null}
          </div>
        </section>
      )}
    </div>
  );
}
