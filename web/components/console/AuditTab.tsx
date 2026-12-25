"use client";

// Append-only audit trail of assistant, staff and system actions.
// Each row's JSON detail opens in a native <details> element.

import { ScrollText } from "lucide-react";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeTone } from "@/components/ui/badge";
import { EmptyState, SkeletonRows } from "@/components/ui/states";
import { Table, Td, Th } from "@/components/ui/table";
import { listAudit } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { describeError, useApiData } from "./ConsoleContext";
import SectionHeader from "./SectionHeader";

const ACTOR_TONE: Record<string, BadgeTone> = {
  agent_llm: "accent",
  mcp: "accent",
  staff: "info",
  system: "neutral",
  customer: "neutral",
};

export default function AuditTab() {
  const { data, error, loading, reload } = useApiData((t) => listAudit(t, 200), []);

  return (
    <section>
      <SectionHeader
        title="Audit log"
        description="Every action by the assistant, your staff and the system. Entries can't be edited."
        onRefresh={reload}
        loading={loading}
      />
      {error ? (
        <Alert tone="danger" title="Couldn't load the audit log">
          {describeError(error, "You need the supervisor role to view the audit log.")}
        </Alert>
      ) : loading && !data ? (
        <SkeletonRows rows={5} />
      ) : data && data.length === 0 ? (
        <EmptyState icon={ScrollText} title="No audit entries yet">
          Tool calls, refunds and staff decisions are recorded here.
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>When</Th>
              <Th>Actor</Th>
              <Th>Action</Th>
              <Th className="hidden lg:table-cell">Conversation</Th>
              <Th>Detail</Th>
            </tr>
          </thead>
          <tbody>
            {data?.map((e) => (
              <tr key={e.id} data-testid="audit-row">
                <Td className="whitespace-nowrap text-muted">{formatDate(e.at)}</Td>
                <Td className="whitespace-nowrap">
                  <Badge tone={ACTOR_TONE[e.actor_type] ?? "neutral"}>{e.actor_type}</Badge>
                  {e.actor_id && <span className="ml-2 text-muted">{e.actor_id}</span>}
                </Td>
                <Td>
                  <code className="text-xs">{e.action}</code>
                </Td>
                <Td className="hidden lg:table-cell">
                  {e.conversation_id ? (
                    <code className="text-xs">{e.conversation_id.slice(0, 8)}…</code>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </Td>
                <Td className="min-w-40">
                  {e.detail && Object.keys(e.detail).length > 0 ? (
                    <details>
                      <summary className="cursor-pointer text-accent">
                        {Object.keys(e.detail).length}{" "}
                        {Object.keys(e.detail).length === 1 ? "field" : "fields"}
                      </summary>
                      <pre className="mt-2 max-w-md overflow-x-auto rounded-md bg-surface-muted p-2 text-xs">
                        {JSON.stringify(e.detail, null, 2)}
                      </pre>
                    </details>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </section>
  );
}
