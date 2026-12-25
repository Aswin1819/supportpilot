"use client";

// Shows what the agent did behind the scenes for one reply: tool calls (order
// lookup, refund...) and guardrail hits (PII redaction, refund cap...). Each chip is
// a native <details> element, so it is collapsible and keyboard-accessible without state.

import { Check, ChevronRight, Shield, Wrench, X } from "lucide-react";
import type { AgentEvent } from "@/lib/api";
import { cn } from "@/lib/utils";

const TOOL_LABEL: Record<string, string> = {
  lookup_order: "Looked up order",
  track_shipment: "Checked shipment",
  search_policy: "Searched policy",
  issue_refund: "Refund tool",
  handoff_to_human: "Handed off",
};

export default function TraceChips({ events }: { events: AgentEvent[] }) {
  if (events.length === 0) return null;
  return (
    <div className="mt-2 flex max-w-full flex-wrap gap-2" aria-label="What the assistant did">
      {events.map((ev, i) =>
        ev.type === "tool_call" ? (
          <details key={i} className="group max-w-full" data-testid="trace-tool">
            <summary
              className={cn(
                "flex cursor-pointer list-none items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium select-none [&::-webkit-details-marker]:hidden",
                ev.ok
                  ? "border-border bg-surface text-muted"
                  : "border-danger/30 bg-danger-soft text-danger",
              )}
            >
              <ChevronRight
                className="size-3 transition-transform group-open:rotate-90"
                aria-hidden
              />
              <Wrench className="size-3" aria-hidden />
              <span>{TOOL_LABEL[ev.name] ?? ev.name}</span>
              {ev.ok ? (
                <Check className="size-3 text-success" aria-label="succeeded" />
              ) : (
                <X className="size-3" aria-label="failed" />
              )}
            </summary>
            <div className="mt-1 rounded-md border border-border bg-surface-muted p-2 text-xs">
              <p className="font-mono text-muted">{ev.name}</p>
              {ev.summary && <p className="mt-1">{ev.summary}</p>}
              <pre className="mt-1 overflow-x-auto whitespace-pre-wrap text-muted">
                {JSON.stringify(ev.input, null, 2)}
              </pre>
            </div>
          </details>
        ) : (
          <details key={i} className="group max-w-full" data-testid="trace-guardrail">
            <summary className="flex cursor-pointer list-none items-center gap-1 rounded-full border border-warning/30 bg-warning-soft px-2 py-0.5 text-xs font-medium text-warning select-none [&::-webkit-details-marker]:hidden">
              <ChevronRight
                className="size-3 transition-transform group-open:rotate-90"
                aria-hidden
              />
              <Shield className="size-3" aria-hidden />
              <span>Guardrail: {ev.name.replace(/_/g, " ")}</span>
            </summary>
            <p className="mt-1 rounded-md border border-border bg-surface-muted p-2 text-xs">
              {ev.detail}
            </p>
          </details>
        ),
      )}
    </div>
  );
}
