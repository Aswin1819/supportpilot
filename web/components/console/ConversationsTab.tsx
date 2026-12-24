"use client";

// Conversation list + transcript viewer. Message content comes back from the
// API already PII-redacted (e.g. "<EMAIL_1>"), and we show it verbatim.

import { useState } from "react";
import { getConversation, listConversations } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { describeError, useApiData } from "./ConsoleContext";
import StatusBadge from "./StatusBadge";
import styles from "./console.module.css";

export default function ConversationsTab() {
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error, loading, reload } = useApiData(listConversations, []);

  if (selected) {
    return <ConversationDetailView id={selected} onBack={() => setSelected(null)} />;
  }

  return (
    <section>
      <div className={styles.toolbar}>
        <h2>Conversations</h2>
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
        <p className={styles.empty}>No conversations yet.</p>
      ) : (
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Last message</th>
                <th>Status</th>
                <th>Channel</th>
                <th>Messages</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {data?.map((c) => (
                <tr
                  key={c.id}
                  className={styles.clickable}
                  onClick={() => setSelected(c.id)}
                  data-testid="conversation-row"
                >
                  <td className={styles.truncate}>
                    {/* A real button keeps the row keyboard-accessible. */}
                    <button className={styles.linkButton} onClick={() => setSelected(c.id)}>
                      {c.last_message || <span className="muted">(no messages)</span>}
                    </button>
                  </td>
                  <td>
                    <StatusBadge status={c.status} />
                  </td>
                  <td>{c.channel}</td>
                  <td>{c.message_count}</td>
                  <td className={styles.nowrap}>{formatDate(c.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ConversationDetailView({ id, onBack }: { id: string; onBack: () => void }) {
  const { data, error, loading } = useApiData((t) => getConversation(t, id), [id]);

  return (
    <section>
      <div className={styles.toolbar}>
        <button className="btn btn-sm" onClick={onBack}>
          ← All conversations
        </button>
        {data && (
          <span className={styles.toolbarRight}>
            <StatusBadge status={data.status} />
            <span className="muted">Started {formatDate(data.created_at)}</span>
          </span>
        )}
      </div>
      <p className="muted">
        Conversation <code>{id}</code>. Content is PII-redacted.
      </p>

      {error ? (
        <p className="alert alert-error">{describeError(error)}</p>
      ) : loading || !data ? (
        <p className="muted">
          <span className="spinner" /> Loading…
        </p>
      ) : (
        <ol className={styles.transcript}>
          {data.messages.map((m, i) => (
            <li key={i} className={`${styles.msg} ${styles[`msg_${m.role}`] ?? ""}`}>
              <div className={styles.msgHead}>
                <strong>{m.role === "tool" ? `tool · ${m.tool_name ?? "unknown"}` : m.role}</strong>
                <span className="muted">{formatDate(m.created_at)}</span>
              </div>
              <div className={m.role === "tool" ? styles.msgTool : styles.msgText}>{m.content}</div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
