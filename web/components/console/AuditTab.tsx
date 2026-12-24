"use client";

// Append-only audit trail of agent, staff and system actions.
// Each row's JSON detail is expandable via a native <details> element.

import { listAudit } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { describeError, useApiData } from "./ConsoleContext";
import styles from "./console.module.css";

export default function AuditTab() {
  const { data, error, loading, reload } = useApiData((t) => listAudit(t, 200), []);

  return (
    <section>
      <div className={styles.toolbar}>
        <h2>Audit log</h2>
        <button className="btn btn-sm" onClick={reload} disabled={loading}>
          Refresh
        </button>
      </div>
      {error ? (
        <p className="alert alert-error">
          {describeError(error, "You need the supervisor role to view the audit log.")}
        </p>
      ) : loading && !data ? (
        <p className="muted">
          <span className="spinner" /> Loading…
        </p>
      ) : data && data.length === 0 ? (
        <p className={styles.empty}>No audit entries.</p>
      ) : (
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>When</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Conversation</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {data?.map((e) => (
                <tr key={e.id} data-testid="audit-row">
                  <td className={styles.nowrap}>{formatDate(e.at)}</td>
                  <td className={styles.nowrap}>
                    <span className="badge">{e.actor_type}</span>{" "}
                    {e.actor_id && <span className="muted">{e.actor_id}</span>}
                  </td>
                  <td>
                    <code>{e.action}</code>
                  </td>
                  <td>{e.conversation_id ? <code>{e.conversation_id}</code> : "—"}</td>
                  <td className={styles.detailCell}>
                    {e.detail && Object.keys(e.detail).length > 0 ? (
                      <details>
                        <summary>{Object.keys(e.detail).length} fields</summary>
                        <pre className={styles.json}>{JSON.stringify(e.detail, null, 2)}</pre>
                      </details>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
