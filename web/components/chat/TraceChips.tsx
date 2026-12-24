"use client";

// Shows what the agent did "behind the scenes" for one reply: tool calls
// (order lookup, refund, ...) and guardrail hits (PII redaction, refund cap...).
// Each chip uses a native <details> element so it is collapsible without
// any state or JavaScript.

import type { AgentEvent } from "@/lib/api";
import styles from "./chat.module.css";

export default function TraceChips({ events }: { events: AgentEvent[] }) {
  if (events.length === 0) return null;
  return (
    <div className={styles.traces} aria-label="Agent trace">
      {events.map((ev, i) =>
        ev.type === "tool_call" ? (
          <details
            key={i}
            className={`${styles.trace} ${ev.ok ? styles.traceOk : styles.traceFail}`}
            data-testid="trace-tool"
          >
            <summary>
              <span className={styles.traceKind}>tool</span>
              <code>{ev.name}</code>
              <span aria-label={ev.ok ? "succeeded" : "failed"}>{ev.ok ? "✓" : "✕"}</span>
            </summary>
            <div className={styles.traceBody}>
              {ev.summary && <p>{ev.summary}</p>}
              <pre>{JSON.stringify(ev.input, null, 2)}</pre>
            </div>
          </details>
        ) : (
          <details
            key={i}
            className={`${styles.trace} ${styles.traceGuard}`}
            data-testid="trace-guardrail"
          >
            <summary>
              <span className={styles.traceKind}>guardrail</span>
              <code>{ev.name}</code>
            </summary>
            <div className={styles.traceBody}>
              <p>{ev.detail}</p>
            </div>
          </details>
        ),
      )}
    </div>
  );
}
