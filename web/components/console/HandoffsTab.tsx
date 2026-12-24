"use client";

// Conversations the AI escalated to a human (e.g. angry customer, policy gap).

import { listHandoffs } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { describeError, useApiData } from "./ConsoleContext";
import StatusBadge from "./StatusBadge";
import styles from "./console.module.css";

export default function HandoffsTab() {
  const { data, error, loading, reload } = useApiData(listHandoffs, []);

  return (
    <section>
      <div className={styles.toolbar}>
        <h2>Human handoffs</h2>
        <button className="btn btn-sm" onClick={reload} disabled={loading}>
          Refresh
        </button>
      </div>
      {error ? (
        <p className="alert alert-error">{describeError(error)}</p>
      ) : loading && !data ? (
        <p className="muted">
          <span className="spinner" /> Loading…
        </p>
      ) : data && data.length === 0 ? (
        <p className={styles.empty}>No handoffs.</p>
      ) : (
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Created</th>
                <th>Reason</th>
                <th>Status</th>
                <th>Conversation</th>
              </tr>
            </thead>
            <tbody>
              {data?.map((h) => (
                <tr key={h.id} data-testid="handoff-row">
                  <td className={styles.nowrap}>{formatDate(h.created_at)}</td>
                  <td>{h.reason}</td>
                  <td>
                    <StatusBadge status={h.status} />
                  </td>
                  <td>
                    <code>{h.conversation_id}</code>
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
