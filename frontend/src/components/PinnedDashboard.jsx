import React from "react";
import VisualizationPanel, { exportRowsToCsv } from "./VisualizationPanel.jsx";

export default function PinnedDashboard({
  pinnedItems,
  onUnpin,
  onClearAll,
  onRunInChat,
}) {
  return (
    <main className="dashboard-page">
      <div className="card">
        <div className="card-header">
          <div>
            <h2>Pinned Executive Dashboard</h2>
            <div className="muted" style={{ fontSize: "0.78rem", marginTop: 2 }}>
              Saved KPIs, charts, and analytical tables from your sessions
            </div>
          </div>
          {pinnedItems.length > 0 && (
            <button type="button" className="btn secondary" onClick={onClearAll}>
              Clear All
            </button>
          )}
        </div>

        {pinnedItems.length === 0 ? (
          <div className="empty-note" style={{ padding: 32 }}>
            No pinned KPIs or charts yet. Run any query in the <strong>Analytics</strong> tab and
            click <strong>Pin to Dashboard</strong> in the Results Inspector.
          </div>
        ) : (
          <div className="dashboard-grid">
            {pinnedItems.map((item) => {
              const rows = item.formattedResult?.rows?.length
                ? item.formattedResult.rows
                : item.queryResult?.rows || [];
              return (
                <section key={item.id} className="pinned-card">
                  <div className="pinned-card-header">
                    <div>
                      <div className="pinned-title">{item.question}</div>
                      <div className="mono muted" style={{ fontSize: "0.7rem", marginTop: 2 }}>
                        Pinned {new Date(item.pinnedAt).toLocaleString()}
                      </div>
                    </div>
                    <div className="pinned-actions">
                      {rows.length > 0 && (
                        <button
                          type="button"
                          className="btn secondary mini"
                          onClick={() => exportRowsToCsv(rows, item.question)}
                        >
                          CSV
                        </button>
                      )}
                      {onRunInChat && (
                        <button
                          type="button"
                          className="btn secondary mini"
                          onClick={() => onRunInChat(item.question)}
                        >
                          Re-run
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn secondary mini danger-btn"
                        onClick={() => onUnpin(item.id)}
                      >
                        Unpin
                      </button>
                    </div>
                  </div>
                  <VisualizationPanel
                    formattedResult={item.formattedResult}
                    queryResult={item.queryResult}
                    cubeMetadata={item.cubeMetadata}
                    compact
                  />
                </section>
              );
            })}
          </div>
        )}
      </div>
    </main>
  );
}
