"use client";

// Conversations the assistant passed to a person (asked for a human, legal threat...).

import { Headset } from "lucide-react";
import { Alert } from "@/components/ui/alert";
import { EmptyState, SkeletonRows } from "@/components/ui/states";
import { Table, Td, Th } from "@/components/ui/table";
import { listHandoffs } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { describeError, useApiData } from "./ConsoleContext";
import SectionHeader from "./SectionHeader";
import StatusBadge from "./StatusBadge";

export default function HandoffsTab() {
  const { data, error, loading, reload } = useApiData(listHandoffs, []);

  return (
    <section>
      <SectionHeader
        title="Human handoffs"
        description="Conversations the assistant passed to your team, with the reason it gave."
        onRefresh={reload}
        loading={loading}
      />
      {error ? (
        <Alert tone="danger" title="Couldn't load handoffs">
          {describeError(error)}
        </Alert>
      ) : loading && !data ? (
        <SkeletonRows />
      ) : data && data.length === 0 ? (
        <EmptyState icon={Headset} title="No handoffs">
          When a customer asks for a person, or the assistant can&apos;t help, the conversation
          lands here.
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Created</Th>
              <Th>Reason</Th>
              <Th>Status</Th>
              <Th className="hidden md:table-cell">Conversation</Th>
            </tr>
          </thead>
          <tbody>
            {data?.map((h) => (
              <tr key={h.id} data-testid="handoff-row">
                <Td className="whitespace-nowrap text-muted">{formatDate(h.created_at)}</Td>
                <Td>{h.reason}</Td>
                <Td>
                  <StatusBadge status={h.status} short />
                </Td>
                <Td className="hidden md:table-cell">
                  <code className="text-xs">{h.conversation_id}</code>
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </section>
  );
}
