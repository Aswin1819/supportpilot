"use client";

// Refund approval queue. Refunds above the store's auto-refund limit wait here
// until a supervisor or admin approves (the refund is issued) or rejects them.
// Waiting requests are listed oldest first. One older than the store's approval SLA
// (24 hours by default) is overdue: it gets a red badge, goes to the top, and any staff
// member can escalate it to a manager.

import { AlertTriangle, ArrowUpCircle, Check, ClipboardCheck, Clock, X } from "lucide-react";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/field";
import { EmptyState, SkeletonRows } from "@/components/ui/states";
import {
  decideApproval,
  escalateApproval,
  listApprovals,
  type Approval,
  type ApprovalFilter,
} from "@/lib/api";
import { formatCents, formatDate } from "@/lib/format";
import { RedirectingToLogin, describeError, useApiData, useConsole } from "./ConsoleContext";
import SectionHeader from "./SectionHeader";
import StatusBadge from "./StatusBadge";

const FORBIDDEN = "You need the supervisor role to approve or reject refunds.";
const FILTERS: { value: ApprovalFilter; label: string }[] = [
  { value: "pending", label: "Waiting" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "all", label: "All" },
];

/** "5 h", "2 d 3 h": waiting time in whole hours, days once it passes a day. */
function formatHours(hours: number): string {
  const h = Math.max(0, Math.floor(hours));
  if (h < 24) return `${h} h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`;
}

const EMPTY: Record<ApprovalFilter, string> = {
  pending: "Nothing is waiting for you. Refunds above the store's limit appear here.",
  approved: "No refunds have been approved yet.",
  rejected: "No refunds have been rejected.",
  all: "No refund requests have needed approval yet.",
};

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
      <SectionHeader
        title="Refund approvals"
        description={
          filter === "pending"
            ? "Refunds above the store's auto-refund limit wait here, oldest first. Anything past the review time is marked overdue and listed first."
            : "Refunds above the store's auto-refund limit wait here for a decision."
        }
        onRefresh={reload}
        loading={loading}
      >
        <label className="sr-only" htmlFor="approval-filter">
          Show
        </label>
        <Select
          id="approval-filter"
          className="w-auto"
          value={filter}
          onChange={(e) => setFilter(e.target.value as ApprovalFilter)}
          data-testid="approval-filter"
        >
          {FILTERS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </Select>
      </SectionHeader>

      {!canDecide && (
        <Alert tone="info" className="mb-4">
          You can view the queue. Approving or rejecting refunds needs the supervisor role.
        </Alert>
      )}

      {error ? (
        <Alert
          tone="danger"
          title="Couldn't load approvals"
          action={
            <Button size="sm" onClick={reload}>
              Try again
            </Button>
          }
        >
          {describeError(error, FORBIDDEN)}
        </Alert>
      ) : loading && !data ? (
        <SkeletonRows />
      ) : data && data.length === 0 ? (
        <EmptyState icon={ClipboardCheck} title="All caught up">
          {EMPTY[filter]}
        </EmptyState>
      ) : (
        <ul className="space-y-4">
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
  const [busy, setBusy] = useState<"approve" | "reject" | "escalate" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: "approve" | "reject") {
    setBusy(decision);
    setError(null);
    try {
      onUpdated(await authed((t) => decideApproval(t, a.id, decision, note.trim())));
    } catch (err) {
      if (!(err instanceof RedirectingToLogin)) setError(describeError(err, FORBIDDEN));
    } finally {
      setBusy(null);
    }
  }

  async function escalate() {
    setBusy("escalate");
    setError(null);
    try {
      onUpdated(await authed((t) => escalateApproval(t, a.id, note.trim())));
    } catch (err) {
      if (!(err instanceof RedirectingToLogin)) setError(describeError(err));
    } finally {
      setBusy(null);
    }
  }

  const isPending = a.status === "pending";
  const canEscalate = isPending && !a.escalated_at;

  return (
    <li
      data-testid="approval-row"
      data-status={a.status}
      data-overdue={a.overdue ? "true" : undefined}
    >
      <Card
        className={
          a.overdue
            ? "border-l-4 border-l-danger"
            : isPending
              ? "border-l-4 border-l-warning"
              : undefined
        }
      >
        <div className="flex flex-col gap-4 p-4 sm:p-6 lg:flex-row lg:items-start">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums">
                {formatCents(a.amount_cents, a.currency)}
              </span>
              <span className="text-sm text-muted">for order {a.order_name}</span>
              <StatusBadge status={a.status} />
              {isPending &&
                (a.overdue ? (
                  <Badge tone="danger" data-testid={`overdue-${a.id}`}>
                    <AlertTriangle className="size-3" aria-hidden /> Overdue · waiting{" "}
                    {formatHours(a.age_hours)}
                  </Badge>
                ) : (
                  <Badge tone="neutral">
                    <Clock className="size-3" aria-hidden /> Review due in{" "}
                    {formatHours(a.sla_hours - a.age_hours)}
                  </Badge>
                ))}
              {a.escalated_at && (
                <Badge tone="warning" data-testid={`escalated-${a.id}`}>
                  <ArrowUpCircle className="size-3" aria-hidden /> Escalated to a manager
                </Badge>
              )}
            </div>
            <p className="mt-2 text-sm leading-6">
              <span className="text-muted">Reason: </span>
              {a.reason}
            </p>
            <dl className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
              <Meta label="Requested">{formatDate(a.requested_at)}</Meta>
              <Meta label="Conversation">
                <code className="text-xs break-all">{a.conversation_id}</code>
              </Meta>
              {a.decided_by && (
                <Meta label="Decided by">
                  {a.decided_by} · {formatDate(a.decided_at)}
                </Meta>
              )}
              {a.escalated_at && (
                <Meta label="Escalated by">
                  {a.escalated_by} · {formatDate(a.escalated_at)}
                  {a.escalation_note ? ` · "${a.escalation_note}"` : ""}
                </Meta>
              )}
              {a.decision_note && <Meta label="Note">{a.decision_note}</Meta>}
              {a.stripe_refund_id && (
                <Meta label="Stripe refund">
                  <code className="text-xs">{a.stripe_refund_id}</code>
                </Meta>
              )}
            </dl>
          </div>

          {isPending && (canDecide || canEscalate) && (
            <div className="w-full space-y-2 lg:w-72">
              <label htmlFor={`note-${a.id}`} className="text-sm font-medium">
                Note{" "}
                <span className="font-normal text-muted">(optional, saved in the audit log)</span>
              </label>
              <Input
                id={`note-${a.id}`}
                placeholder="e.g. Checked with the warehouse"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                data-testid={`note-${a.id}`}
              />
              {canDecide && (
                <div className="flex gap-2">
                  <Button
                    variant="primary"
                    size="sm"
                    className="flex-1"
                    disabled={busy !== null}
                    onClick={() => decide("approve")}
                    data-testid={`approve-${a.id}`}
                  >
                    <Check /> {busy === "approve" ? "Approving…" : "Approve & refund"}
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    className="flex-1"
                    disabled={busy !== null}
                    onClick={() => decide("reject")}
                    data-testid={`reject-${a.id}`}
                  >
                    <X /> {busy === "reject" ? "Rejecting…" : "Reject"}
                  </Button>
                </div>
              )}
              {canEscalate && (
                <Button
                  size="sm"
                  className="w-full"
                  disabled={busy !== null}
                  onClick={escalate}
                  data-testid={`escalate-${a.id}`}
                >
                  <ArrowUpCircle /> {busy === "escalate" ? "Escalating…" : "Escalate to a manager"}
                </Button>
              )}
              {error && <Alert tone="danger">{error}</Alert>}
            </div>
          )}
        </div>
      </Card>
    </li>
  );
}

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}
