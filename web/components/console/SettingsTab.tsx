"use client";

// Tenant policy settings (admin only). The auto-refund limit is stored in
// cents by the API, but edited here in major units (e.g. dollars).

import { useEffect, useState } from "react";
import { getSettings, updateSettings } from "@/lib/api";
import { formatCents } from "@/lib/format";
import { RedirectingToLogin, describeError, useApiData, useConsole } from "./ConsoleContext";
import styles from "./console.module.css";

export default function SettingsTab() {
  const { authed } = useConsole();
  const { data, setData, error, loading } = useApiData(getSettings, []);

  // Form fields are strings so the user can type freely; we validate on save.
  const [limit, setLimit] = useState("");
  const [currency, setCurrency] = useState("");
  const [maxRefunds, setMaxRefunds] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  // Populate the form whenever fresh settings arrive.
  useEffect(() => {
    if (!data) return;
    setLimit((data.auto_refund_limit_cents / 100).toFixed(2));
    setCurrency(data.currency);
    setMaxRefunds(String(data.max_refunds_per_conversation));
  }, [data]);

  async function onSave(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);

    const limitNum = Number(limit);
    const maxNum = Number(maxRefunds);
    const cur = currency.trim().toUpperCase();
    if (!Number.isFinite(limitNum) || limitNum < 0) {
      return setMessage({ ok: false, text: "Auto-refund limit must be a positive amount." });
    }
    if (!Number.isInteger(maxNum) || maxNum < 0) {
      return setMessage({ ok: false, text: "Max refunds must be a whole number." });
    }
    if (!/^[A-Z]{3}$/.test(cur)) {
      return setMessage({ ok: false, text: "Currency must be a 3-letter ISO code, e.g. USD." });
    }

    setSaving(true);
    try {
      const updated = await authed((t) =>
        updateSettings(t, {
          auto_refund_limit_cents: Math.round(limitNum * 100),
          currency: cur,
          max_refunds_per_conversation: maxNum,
        }),
      );
      setData(updated);
      setMessage({ ok: true, text: "Settings saved." });
    } catch (err) {
      if (!(err instanceof RedirectingToLogin)) {
        setMessage({ ok: false, text: describeError(err, "You need the admin role.") });
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <div className={styles.toolbar}>
        <h2>Tenant settings</h2>
      </div>
      {error ? (
        <p className="alert alert-error">{describeError(error, "You need the admin role.")}</p>
      ) : loading || !data ? (
        <p className="muted">
          <span className="spinner" /> Loading…
        </p>
      ) : (
        <form className={`card ${styles.settings}`} onSubmit={onSave}>
          <label className={styles.field}>
            <span>Auto-refund limit ({currency || data.currency})</span>
            <input
              className="input"
              type="number"
              min="0"
              step="0.01"
              value={limit}
              onChange={(e) => setLimit(e.target.value)}
              data-testid="settings-limit"
            />
            <small className="muted">
              Refunds up to this amount are issued automatically; larger ones go
              to the approval queue. Currently{" "}
              {formatCents(data.auto_refund_limit_cents, data.currency)}.
            </small>
          </label>
          <label className={styles.field}>
            <span>Currency</span>
            <input
              className="input"
              maxLength={3}
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
              data-testid="settings-currency"
            />
          </label>
          <label className={styles.field}>
            <span>Max refunds per conversation</span>
            <input
              className="input"
              type="number"
              min="0"
              step="1"
              value={maxRefunds}
              onChange={(e) => setMaxRefunds(e.target.value)}
              data-testid="settings-max-refunds"
            />
          </label>
          {message && (
            <p className={`alert ${message.ok ? "alert-info" : "alert-error"}`}>{message.text}</p>
          )}
          <div>
            <button className="btn btn-primary" disabled={saving} data-testid="settings-save">
              {saving ? "Saving…" : "Save settings"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
