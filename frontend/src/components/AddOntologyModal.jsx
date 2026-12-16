import React, { useEffect, useState } from "react";

export default function AddOntologyModal({
  open,
  activeOntologyId,
  authStatus,
  onClose,
  onSelectOntology,
  onImportedOntology,
}) {
  const [ontologies, setOntologies] = useState([]);
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState(null);
  const [nameInput, setNameInput] = useState("");
  const [file, setFile] = useState(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setLoading(true);
    fetch("/api/ontologies", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        setOntologies(data?.ontologies || []);
      })
      .catch(() => setError("Failed to load ontologies."))
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  async function handleImport(e) {
    e.preventDefault();
    if (!file || importing) return;
    setImporting(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      if (nameInput.trim()) {
        form.append("name", nameInput.trim());
      }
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
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Import failed (HTTP ${resp.status})`);
      }
      setFile(null);
      setNameInput("");
      await onImportedOntology(data?.ontology_id, data?.ontology_name);
      onClose();
    } catch (err) {
      setError(err.message || "Ontology import failed.");
    } finally {
      setImporting(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Select or Add Ontology</h3>
          <button type="button" className="agy-icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        {error && (
          <div className="alert-box err" style={{ marginBottom: 12 }}>
            {error}
          </div>
        )}

        <div className="modal-section">
          <div className="agy-section-label" style={{ paddingLeft: 0 }}>
            Available Ontologies
          </div>
          {loading ? (
            <div className="empty-note">Loading ontologies...</div>
          ) : (
            <div className="modal-ont-list">
              {ontologies.map((ont) => {
                const isCurrent = ont.ontology_id === activeOntologyId;
                return (
                  <button
                    key={ont.ontology_id}
                    type="button"
                    className={`modal-ont-item ${isCurrent ? "active" : ""}`}
                    onClick={() => {
                      onSelectOntology(ont.ontology_id, ont.ontology_name);
                      onClose();
                    }}
                  >
                    <div className="modal-ont-main">
                      <span>📁</span>
                      <span className="modal-ont-name">{ont.ontology_name}</span>
                    </div>
                    <span className="mono muted" style={{ fontSize: "0.72rem" }}>
                      {ont.triple_count} triples {isCurrent ? "• Current" : ""}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <form className="modal-section modal-import-form" onSubmit={handleImport}>
          <div className="agy-section-label" style={{ paddingLeft: 0 }}>
            Import New Ontology (.ttl, .owl, .rdf, .jsonld)
          </div>
          <input
            type="text"
            className="modal-input"
            placeholder="Optional display name..."
            value={nameInput}
            onChange={(e) => setNameInput(e.target.value)}
            disabled={importing}
          />
          <input
            type="file"
            accept=".ttl,.owl,.rdf,.xml,.jsonld,.nt"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            disabled={importing}
          />
          <button type="submit" className="btn" disabled={!file || importing}>
            {importing ? "Importing..." : "Add Ontology"}
          </button>
        </form>
      </div>
    </div>
  );
}
