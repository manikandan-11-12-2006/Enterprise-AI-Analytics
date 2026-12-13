import React from "react";

export default function TransparencyHeader({ health, authStatus, onLogout }) {
  const authMode = authStatus?.auth_mode ?? health?.auth?.mode ?? "disabled";
  const isOidc = authMode === "oidc";
  const isAuthed = Boolean(authStatus?.authenticated);
  const authUser = authStatus?.user;

  return (
    <header className="topbar">
      <div className="brand-area">
        <div className="valeo-logo-wrap">
          <img src="/Valeo_Logo.svg" alt="Valeo" className="valeo-logo-img" />
        </div>
        <div className="brand">
          <h1>Enterprise AI Analytics</h1>
        </div>
      </div>

      {isOidc && isAuthed && onLogout && (
        <div className="status-pills">
          {authUser && (
            <span className="pill ok">
              {authUser.display_name || authUser.user_id} ({authUser.role})
            </span>
          )}
          <button type="button" className="btn secondary auth-logout-btn" onClick={onLogout}>
            Sign Out
          </button>
        </div>
      )}
    </header>
  );
}
