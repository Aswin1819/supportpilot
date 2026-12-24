"use client";

// Staff console shell: ensures the user is signed in, loads /v1/me, then
// renders the header and the role-appropriate tabs.

import { useEffect, useState } from "react";
import { getMe, type Me, type Role } from "@/lib/api";
import { logout } from "@/lib/oidc";
import {
  ConsoleProvider,
  RedirectingToLogin,
  callWithToken,
  describeError,
} from "./ConsoleContext";
import ApprovalsTab from "./ApprovalsTab";
import ConversationsTab from "./ConversationsTab";
import HandoffsTab from "./HandoffsTab";
import AuditTab from "./AuditTab";
import SettingsTab from "./SettingsTab";
import styles from "./console.module.css";

type TabKey = "approvals" | "conversations" | "handoffs" | "audit" | "settings";

interface TabDef {
  key: TabKey;
  label: string;
  /** Roles allowed to see the tab; undefined = everyone signed in. */
  roles?: Role[];
}

const TABS: TabDef[] = [
  { key: "approvals", label: "Approvals" },
  { key: "conversations", label: "Conversations" },
  { key: "handoffs", label: "Handoffs" },
  { key: "audit", label: "Audit log", roles: ["supervisor", "admin"] },
  { key: "settings", label: "Settings", roles: ["admin"] },
];

export default function ConsoleApp() {
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("approvals");

  useEffect(() => {
    // callWithToken redirects to the IdP if there is no valid token.
    callWithToken(getMe)
      .then(setMe)
      .catch((err) => {
        if (!(err instanceof RedirectingToLogin)) setError(describeError(err));
      });
  }, []);

  if (error) {
    return (
      <main className={styles.centered}>
        <div className={`card ${styles.statusCard}`}>
          <h1>Could not load the console</h1>
          <p className="alert alert-error">{error}</p>
          <button className="btn" onClick={() => logout()}>
            Sign out
          </button>
        </div>
      </main>
    );
  }

  if (!me) {
    return (
      <main className={styles.centered}>
        <p className="muted">
          <span className="spinner" /> Checking your session…
        </p>
      </main>
    );
  }

  const visibleTabs = TABS.filter((t) => !t.roles || t.roles.some((r) => me.roles.includes(r)));

  return (
    <ConsoleProvider me={me}>
      <div className={styles.layout}>
        <header className={styles.topbar}>
          <div className={styles.brand}>
            <strong>SupportPilot</strong>
            <span className={styles.tenant} data-testid="tenant-name">
              {me.tenant_name}
            </span>
          </div>
          <div className={styles.user}>
            <div className={styles.userText}>
              <span className={styles.userName} data-testid="user-name">
                {me.name || me.username}
              </span>
              <span className={styles.roles}>
                {me.roles.length ? (
                  me.roles.map((r) => (
                    <span key={r} className="badge badge-accent">
                      {r}
                    </span>
                  ))
                ) : (
                  <span className="badge">no roles</span>
                )}
              </span>
            </div>
            <button className="btn btn-sm" onClick={() => logout()} data-testid="logout">
              Sign out
            </button>
          </div>
        </header>

        <nav className={styles.tabs} role="tablist">
          {visibleTabs.map((t) => (
            <button
              key={t.key}
              role="tab"
              aria-selected={tab === t.key}
              className={`${styles.tab} ${tab === t.key ? styles.tabActive : ""}`}
              onClick={() => setTab(t.key)}
              data-testid={`tab-${t.key}`}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <main className={styles.content}>
          {tab === "approvals" && <ApprovalsTab />}
          {tab === "conversations" && <ConversationsTab />}
          {tab === "handoffs" && <HandoffsTab />}
          {tab === "audit" && <AuditTab />}
          {tab === "settings" && <SettingsTab />}
        </main>
      </div>
    </ConsoleProvider>
  );
}
