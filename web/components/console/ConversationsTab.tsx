"use client";

// Conversation list and transcript viewer. Message content comes back from the
// API already PII-redacted (e.g. "<EMAIL_1>"), and is shown as-is.

import { ArrowLeft, Bot, MessagesSquare, ShieldCheck, User, Wrench } from "lucide-react";
import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState, Loading, SkeletonRows } from "@/components/ui/states";
import { Table, Td, Th } from "@/components/ui/table";
import { getConversation, listConversations } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";
import { describeError, useApiData } from "./ConsoleContext";
import SectionHeader from "./SectionHeader";
import StatusBadge from "./StatusBadge";

export default function ConversationsTab() {
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error, loading, reload } = useApiData(listConversations, []);

  if (selected) {
    return <ConversationDetailView id={selected} onBack={() => setSelected(null)} />;
  }

  return (
    <section>
      <SectionHeader
        title="Conversations"
        description="Every customer chat for this store, newest first. Select one to read it."
        onRefresh={reload}
        loading={loading}
      />
      {error ? (
        <Alert tone="danger" title="Couldn't load conversations">
          {describeError(error)}
        </Alert>
      ) : loading && !data ? (
        <SkeletonRows />
      ) : data && data.length === 0 ? (
        <EmptyState icon={MessagesSquare} title="No conversations yet">
          Chats appear here as soon as a customer sends their first message.
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Last message</Th>
              <Th>Status</Th>
              <Th className="hidden sm:table-cell">Channel</Th>
              <Th className="hidden sm:table-cell">Messages</Th>
              <Th>Updated</Th>
            </tr>
          </thead>
          <tbody>
            {data?.map((c) => (
              <tr
                key={c.id}
                className="cursor-pointer transition-colors hover:bg-surface-muted"
                onClick={() => setSelected(c.id)}
                data-testid="conversation-row"
              >
                <Td className="max-w-xs">
                  {/* A real button keeps the row keyboard-accessible. */}
                  <button
                    className="block max-w-full truncate rounded text-left font-medium hover:text-accent"
                    onClick={() => setSelected(c.id)}
                  >
                    {c.last_message || <span className="text-muted">(no messages)</span>}
                  </button>
                </Td>
                <Td>
                  <StatusBadge status={c.status} short />
                </Td>
                <Td className="hidden capitalize sm:table-cell">{c.channel}</Td>
                <Td className="hidden tabular-nums sm:table-cell">{c.message_count}</Td>
                <Td className="whitespace-nowrap text-muted">{formatDate(c.updated_at)}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </section>
  );
}

const ROLE = {
  user: { label: "Customer", icon: User, cls: "bg-surface" },
  assistant: { label: "Assistant", icon: Bot, cls: "bg-accent-soft/60" },
  tool: { label: "Tool", icon: Wrench, cls: "bg-surface-muted" },
} as const;

function ConversationDetailView({ id, onBack }: { id: string; onBack: () => void }) {
  const { data, error, loading } = useApiData((t) => getConversation(t, id), [id]);

  return (
    <section>
      <div className="mb-6 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={onBack}>
          <ArrowLeft /> All conversations
        </Button>
        {data && (
          <span className="flex items-center gap-2 text-sm text-muted">
            <StatusBadge status={data.status} short /> Started {formatDate(data.created_at)}
          </span>
        )}
      </div>
      <p className="mb-4 flex items-center gap-1.5 text-sm text-muted">
        <ShieldCheck className="size-4 text-success" aria-hidden />
        Personal details are masked, for example &lt;EMAIL_1&gt;.
        <code className="ml-auto hidden text-xs sm:inline">{id}</code>
      </p>

      {error ? (
        <Alert tone="danger" title="Couldn't load this conversation">
          {describeError(error)}
        </Alert>
      ) : loading || !data ? (
        <Loading />
      ) : (
        <ol className="space-y-2">
          {data.messages.map((m, i) => {
            const r = ROLE[m.role as keyof typeof ROLE] ?? ROLE.tool;
            return (
              <li key={i} className={cn("rounded-lg border border-border p-4", r.cls)}>
                <div className="mb-1 flex items-center gap-2 text-xs">
                  <r.icon className="size-3.5 text-muted" aria-hidden />
                  <span className="font-semibold">
                    {m.role === "tool" ? `Tool · ${m.tool_name ?? "unknown"}` : r.label}
                  </span>
                  <span className="ml-auto text-muted">{formatDate(m.created_at)}</span>
                </div>
                <div
                  className={cn(
                    "text-sm leading-6 break-words whitespace-pre-wrap",
                    m.role === "tool" && "font-mono text-xs text-muted",
                  )}
                >
                  {m.content}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
