import React, { useMemo, useState } from "react";

function formatRelativeTime(ts) {
  if (!ts) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  const diffDay = Math.floor(diffHr / 24);
  return `${diffDay}d`;
}

export default function ConversationSidebar({
  sessions,
  activeSessionId,
  activeOntologyId,
  activeOntologyName,
  collapsed,
  onToggleCollapse,
  onNewChat,
  onNewChatInOntology,
  onOpenAddOntology,
  onSelectSession,
  onTogglePinSession,
  onDeleteSession,
}) {
  const [expandedGroups, setExpandedGroups] = useState({});
  const [collapsedFolders, setCollapsedFolders] = useState({});

  const grouped = useMemo(() => {
    const map = new Map();

    // Ensure the currently active ontology always appears at the top
    const currentOntId = activeOntologyId || "default-automotive";
    const currentOntName = activeOntologyName || "Automotive Enterprise Intelligence Ontology";
    map.set(currentOntId, {
      ontologyId: currentOntId,
      ontologyName: currentOntName,
      items: [],
    });

    for (const s of sessions) {
      const ontId = s.ontologyId || "default-automotive";
      const ontName = s.ontologyName || "Automotive Enterprise Intelligence Ontology";
      if (!map.has(ontId)) {
        map.set(ontId, { ontologyId: ontId, ontologyName: ontName, items: [] });
      }
      map.get(ontId).items.push(s);
    }

    // Sort items inside each ontology: pinned first, then newest updatedAt
    for (const group of map.values()) {
      group.items.sort((a, b) => {
        if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1;
        return (b.updatedAt || 0) - (a.updatedAt || 0);
      });
    }

    return Array.from(map.values());
  }, [sessions, activeOntologyId, activeOntologyName]);

  if (collapsed) {
    return (
      <aside className="agy-sidebar collapsed">
        <button
          type="button"
          className="agy-icon-btn"
          title="Expand History Sidebar"
          onClick={onToggleCollapse}
        >
          ☰
        </button>
        <button
          type="button"
          className="agy-icon-btn"
          title="New Conversation"
          onClick={onNewChat}
        >
          +
        </button>
      </aside>
    );
  }

  return (
    <aside className="agy-sidebar" aria-label="Conversation History">
      <div className="agy-sidebar-top">
        <button type="button" className="agy-new-btn" onClick={onNewChat}>
          <span>+</span>
          <span>New Conversation</span>
        </button>
        <button
          type="button"
          className="agy-icon-btn"
          title="Collapse Sidebar"
          onClick={onToggleCollapse}
        >
          ◧
        </button>
      </div>

      <div className="agy-section-header">
        <span className="agy-section-label">Ontologies</span>
        <button
          type="button"
          className="agy-folder-add"
          title="Select or Add Ontology"
          onClick={onOpenAddOntology}
        >
          +
        </button>
      </div>

      <div className="agy-groups-scroll">
        {grouped.map((group) => {
          const isFolderClosed = Boolean(collapsedFolders[group.ontologyId]);
          const isExpanded = Boolean(expandedGroups[group.ontologyId]);
          const visibleItems = isExpanded ? group.items : group.items.slice(0, 5);
          const hasMore = group.items.length > 5;

          return (
            <div key={group.ontologyId} className="agy-group">
              <div className="agy-folder-row">
                <button
                  type="button"
                  className="agy-folder-btn"
                  onClick={() =>
                    setCollapsedFolders((prev) => ({
                      ...prev,
                      [group.ontologyId]: !prev[group.ontologyId],
                    }))
                  }
                  title={group.ontologyName}
                >
                  <span className="agy-folder-icon">📁</span>
                  <span className="agy-folder-name">{group.ontologyName}</span>
                </button>
                <button
                  type="button"
                  className="agy-folder-add"
                  title={`New chat in ${group.ontologyName}`}
                  onClick={() => onNewChatInOntology(group.ontologyId, group.ontologyName)}
                >
                  +
                </button>
              </div>

              {!isFolderClosed && (
                <div className="agy-conv-list">
                  {group.items.length === 0 ? (
                    <div className="agy-empty-group">No conversations yet</div>
                  ) : (
                    visibleItems.map((item) => {
                      const isActive = item.sessionId === activeSessionId;
                      return (
                        <div
                          key={item.sessionId}
                          className={`agy-conv-item ${isActive ? "active" : ""}`}
                          onClick={() => onSelectSession(item.sessionId)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              onSelectSession(item.sessionId);
                            }
                          }}
                        >
                          <span className="agy-conv-title" title={item.title}>
                            {item.title}
                          </span>
                          <span className="agy-conv-meta">
                            {item.pinned && <span className="agy-pin-badge" title="Pinned">📌</span>}
                            <span className="agy-conv-time">
                              {formatRelativeTime(item.updatedAt)}
                            </span>
                          </span>
                          <span
                            className="agy-conv-actions"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              className="agy-mini-action"
                              title={item.pinned ? "Unpin" : "Pin"}
                              onClick={() => onTogglePinSession(item.sessionId)}
                            >
                              {item.pinned ? "★" : "☆"}
                            </button>
                            <button
                              type="button"
                              className="agy-mini-action danger"
                              title="Delete conversation"
                              onClick={() => onDeleteSession(item.sessionId)}
                            >
                              ×
                            </button>
                          </span>
                        </div>
                      );
                    })
                  )}

                  {hasMore && (
                    <button
                      type="button"
                      className="agy-see-more"
                      onClick={() =>
                        setExpandedGroups((prev) => ({
                          ...prev,
                          [group.ontologyId]: !prev[group.ontologyId],
                        }))
                      }
                    >
                      {isExpanded ? "See less" : `See all (${group.items.length})`}
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
