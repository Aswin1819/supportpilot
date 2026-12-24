"use client";

// Refund approval queue. Refunds above the tenant's auto-refund limit wait
// here until a supervisor/admin approves (refund is issued) or rejects them.

import { useState } from "react";
import {
  decideApproval,
  listApprovals,
  type Approval,
  type ApprovalFilter,
} from "@/lib/api";
import { formatCents, formatDate } from "@/lib/format";
import { RedirectingToLogin, describeError, useApiData, useConsole } from "./ConsoleContext";
import StatusBadge from "./StatusBadge";
import styles from "./console.module.css";

const FORBIDDEN = "You need the supervisor role to decide refunds.";
const FILTERS: ApprovalFilter[] = ["pending", "approved", "rejected", "all"];

export default function ApprovalsTab() {
  const { hasRole } = useConsole();
  const [filter, setFilter] = useState<ApprovalFilter>("pending");
  const { data, setData, error, loading, reload } = useApiData(
    (t) => listApprovals(t, filter),
    [filter],
  );
  const canDecide = hasRole("supervisor", "admin");

  // Replace one approval in the list with the server's updated copy.
  function onUpdated(updated: Approval) {
    setData((prev) => prev?.map((a) => (a.id === updated.id ? updated : a)) ?? null);
  }

  return (
    <section>
      <div className={styles.toolbar}>
        <h2>Refund approvals</h2>
        <div className={styles.toolbarRight}>
          <label className="sr-only" htmlFor="approval-filter">
            Status
          </label>
          <select
            id="approval-filter"
            className={`input ${styles.select}`}
            value={filter}
            onChange={(e) => setFilter(e.target.value as ApprovalFilter)}
            data-testid="approval-filter"
          >
            {FILTERS.map((f) => (
              <option key={f} value={f}>
                {f[0].toUpperCase() + f.slice(1)}
              </option>
            ))}
          </select>
          <button className="btn btn-sm" onClick={reload} disabled={loading}>
            Refresh
          </button>
        </div>
      </div>

      {!canDecide && (
        <p className="alert alert-info">
          You can view the queue. Approving or rejecting refunds needs the
          supervisor role.
        </p>
      )}

      {error ? (
        <p className="alert alert-error">{describeError(error, FORBIDDEN)}</p>
      ) : loading && !data ? (
        <p className="muted">
          <span className="spinner" /> Loading…
        </p>
      ) : data && data.length === 0 ? (
        <p className={styles.empty}>No {filter === "all" ? "" : filter} approvals.</p>
      ) : (
        <ul className={styles.approvalList}>
          {data?.map((a) => (
            <ApprovalRow key={a.id} approval={a} canDecide={canDecide} onUpdated={onUpdated} />
          ))}
        </ul>
      )}
    </section>
  );
}

function ApprovalRow({
  approval: a,
  canDecide,
  onUpdated,
}: {
  approval: Approval;
  canDecide: boolean;
  onUpdated: (a: Approval) => void;
}) {
  const { authed } = useConsole();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: "approve" | "reject") {
    setBusy(true);
    setError(null);
    try {
      onUpdated(await authed((t) => decideApproval(t, a.id, decision, note.trim())));
    } catch (err) {
      if (!(err instanceof RedirectingToLogin)) setError(describeError(err, FORBIDDEN));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className={`card ${styles.approval}`} data-testid="approval-row" data-status={a.status}>
      <div className={styles.approvalMain}>
        <div className={styles.approvalHead}>
          <span className={styles.amount}>{formatCents(a.amount_cents, a.currency)}</span>
          <span className="muted">order {a.order_name}</span>
          <StatusBadge status={a.status} />
        </div>
        <p className={styles.reason}>{a.reason}</p>
        <dl className={styles.meta}>
          <div>
            <dt>Requested</dt>
            <dd>{formatDate(a.requested_at)}</dd>
          </div>
          <div>
            <dt>Conversation</dt>
            <dd>
              <code>{a.conversation_id}</code>
            </dd>
          </div>
          {a.decided_by && (
            <div>
              <dt>Decided by</dt>
              <dd>
                {a.decided_by} · {formatDate(a.decided_at)}
              </dd>
            </div>
          )}
          {a.decision_note && (
            <div>
              <dt>Note</dt>
              <dd>{a.decision_note}</dd>
            </div>
          )}
          {a.stripe_refund_id && (
            <div>
              <dt>Stripe refund</dt>
              <dd>
                <code>{a.stripe_refund_id}</code>
              </dd>
            </div>
          )}
        </dl>
      </div>

      {a.status === "pending" && canDecide && (
        <div className={styles.decision}>
          <input
            className="input"
            placeholder="Note (optional)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            aria-label={`Decision note for ${a.order_name}`}
            data-testid={`note-${a.id}`}
          />
          <div className={styles.decisionButtons}>
            <button
              className="btn btn-primary btn-sm"
              disabled={busy}
              onClick={() => decide("approve")}
              data-testid={`approve-${a.id}`}
            >
              Approve
            </button>
            <button
              className="btn btn-danger btn-sm"
              disabled={busy}
              onClick={() => decide("reject")}
              data-testid={`reject-${a.id}`}
            >
              Reject
            </button>
          </div>
          {error && <p className="alert alert-error">{error}</p>}
        </div>
      )}
    </li>
  );
}
