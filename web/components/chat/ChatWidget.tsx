"use client";

// Customer-facing chat. No login: the tenant comes from the URL slug.
// Flow: load store config -> start a conversation on the first message -> exchange messages.

import { ArrowUp, Headset, Lock, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { Spinner } from "@/components/ui/states";
import {
  ApiError,
  createConversation,
  getPublicConfig,
  sendMessage,
  type AgentEvent,
  type ConversationStatus,
  type PendingConfirmation,
  type PublicConfig,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import RichText from "./RichText";
import TraceChips from "./TraceChips";

interface ChatItem {
  id: number;
  role: "user" | "assistant";
  text: string;
  events?: AgentEvent[];
}

const SUGGESTIONS: Record<string, { label: string; text: string }[]> = {
  acme: [
    { label: "Track an order", text: "Where is my order #1001? My email is jane.doe@example.com" },
    { label: "Return policy", text: "What is your return policy for sale items?" },
    {
      label: "Small refund",
      text: "I want a refund of $45 for order #1002, email jane.doe@example.com. The socks were unused, I changed my mind.",
    },
    {
      label: "Large refund (needs approval)",
      text: "Refund $250 for order #1003, email raj.patel@example.com. The jacket didn't fit and is unused.",
    },
  ],
  globex: [
    { label: "Track an order", text: "Where is order #2001? Email jane.doe@example.com" },
    { label: "Return policy", text: "How long do I have to return bedding?" },
    { label: "Talk to a person", text: "I'd like to talk to a human, please." },
  ],
};

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 404) return "We couldn't find this store. Check the link and try again.";
    if (err.status === 503) return "The assistant is busy right now. Please try again in a moment.";
    if (err.status === 429) return "You're sending messages too quickly. Please wait a moment.";
    return err.message;
  }
  return "We couldn't reach the assistant. Check your connection and try again.";
}

export default function ChatWidget({ tenant }: { tenant: string }) {
  const [config, setConfig] = useState<PublicConfig | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [initError, setInitError] = useState<string | null>(null);

  const [items, setItems] = useState<ChatItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  // The text of a message that failed to send, so "Try again" can resend it.
  const [failedText, setFailedText] = useState<string | null>(null);

  const [status, setStatus] = useState<ConversationStatus>("open");
  const [pending, setPending] = useState<PendingConfirmation | null>(null);

  const nextId = useRef(1);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Start-up loads the store config only. The conversation is created on the first
  // message, so page views (and React StrictMode's double effects) don't create empty ones.
  const init = useCallback(async () => {
    setInitError(null);
    try {
      setConfig(await getPublicConfig(tenant));
    } catch (err) {
      setInitError(errorText(err));
    }
  }, [tenant]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- data fetch on mount
    init();
  }, [init]);

  // Keep the newest message in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [items, sending, pending]);

  // Grow the textarea with its content, up to about five lines.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
    el.style.overflowY = el.scrollHeight > 160 ? "auto" : "hidden";
  }, [input]);

  // `appendUser` is false when retrying: the bubble is already on screen.
  async function send(text: string, appendUser = true) {
    const trimmed = text.trim();
    if (!trimmed || !config || sending) return;

    if (appendUser) {
      setItems((prev) => [...prev, { id: nextId.current++, role: "user", text: trimmed }]);
      setInput("");
    }
    setSending(true);
    setSendError(null);
    setFailedText(null);
    setPending(null);

    try {
      let cid = conversationId;
      if (!cid) {
        cid = (await createConversation(tenant)).conversation_id;
        setConversationId(cid);
      }
      const res = await sendMessage(tenant, cid, trimmed);
      setItems((prev) => [
        ...prev,
        { id: nextId.current++, role: "assistant", text: res.reply, events: res.events ?? [] },
      ]);
      setStatus(res.status);
      setPending(res.pending_confirmation);
    } catch (err) {
      setSendError(errorText(err));
      setFailedText(trimmed);
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  }

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    send(input);
  }

  // Enter sends, Shift+Enter inserts a newline.
  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter (or any modifier) adds a new line. While an IME is composing
    // (Japanese, Chinese, Korean), Enter confirms the text instead, so it must not send.
    if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    if (e.nativeEvent.isComposing || e.keyCode === 229 || e.repeat) return;
    send(input);
  }

  const ready = !!config && !initError;
  const storeName = config?.name ?? tenant;
  const suggestions = SUGGESTIONS[tenant] ?? SUGGESTIONS.acme;

  return (
    <div className="flex h-dvh flex-col">
      <AppHeader />
      <main
        id="main"
        className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col sm:px-6 sm:py-6"
      >
        <section
          aria-label={`Support chat with ${storeName}`}
          className="flex min-h-0 flex-1 flex-col overflow-hidden border-border bg-surface sm:rounded-xl sm:border sm:shadow-sm"
        >
          {/* Store header */}
          <div className="flex items-center gap-4 border-b border-border px-4 py-4 sm:px-6">
            <div
              className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary text-base font-semibold text-primary-foreground"
              aria-hidden
            >
              {storeName.slice(0, 1).toUpperCase()}
            </div>
            <div className="min-w-0 flex-1">
              <h1 className="truncate font-semibold" data-testid="store-name">
                {config ? config.name : initError ? "Store unavailable" : "Loading store…"}
              </h1>
              <p className="flex items-center gap-1.5 text-sm text-muted">
                <span
                  className={cn(
                    "size-2 rounded-full",
                    initError
                      ? "bg-danger"
                      : status === "escalated"
                        ? "bg-warning-solid"
                        : ready
                          ? "bg-success"
                          : "bg-input",
                  )}
                  aria-hidden
                />
                {initError
                  ? "Chat is unavailable"
                  : status === "escalated"
                    ? "A support agent will follow up"
                    : "AI assistant · usually replies in seconds"}
              </p>
            </div>
          </div>

          {/* Transcript */}
          <div
            className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-6 sm:px-6"
            aria-live="polite"
            aria-busy={sending}
          >
            {initError && (
              <Alert
                tone="danger"
                title="Chat could not start"
                action={
                  <Button size="sm" onClick={init}>
                    <RotateCcw /> Try again
                  </Button>
                }
              >
                {initError}
              </Alert>
            )}

            {!initError && !ready && (
              <p
                role="status"
                className="flex items-center justify-center gap-2 py-12 text-sm text-muted"
              >
                <Spinner /> Connecting to {tenant}…
              </p>
            )}

            {ready && items.length === 0 && (
              <div className="py-6 text-center">
                <p className="text-lg font-semibold">Hi! How can we help?</p>
                <p className="mx-auto mt-1 max-w-md text-sm text-muted">
                  Ask about an order, a return or a refund. Include your order number and the email
                  you used, so we can find it.
                </p>
                <div className="mt-6 flex flex-wrap justify-center gap-2">
                  {suggestions.map((s) => (
                    <button
                      key={s.label}
                      className="rounded-full border border-border bg-surface px-3 py-1.5 text-sm font-medium text-foreground transition-colors hover:border-ring hover:bg-accent-soft"
                      onClick={() => send(s.text)}
                      data-testid="chat-suggestion"
                    >
                      {s.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {items.map((m) =>
              m.role === "user" ? (
                <div key={m.id} className="flex justify-end">
                  <div
                    className="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-4 py-2 text-sm leading-6 whitespace-pre-wrap text-primary-foreground"
                    data-testid="chat-message"
                    data-role="user"
                  >
                    {m.text}
                  </div>
                </div>
              ) : (
                <div key={m.id} className="flex flex-col items-start">
                  <div
                    className="max-w-[85%] rounded-2xl rounded-bl-sm bg-surface-muted px-4 py-2 text-sm leading-6"
                    data-testid="chat-message"
                    data-role="assistant"
                  >
                    <RichText text={m.text} />
                  </div>
                  {m.events && <TraceChips events={m.events} />}
                </div>
              ),
            )}

            {sending && (
              <div className="flex">
                <div
                  className="flex items-center gap-1 rounded-2xl rounded-bl-sm bg-surface-muted px-4 py-3"
                  data-testid="chat-loading"
                  role="status"
                  aria-label="Assistant is typing"
                >
                  {[0, 150, 300].map((d) => (
                    <span
                      key={d}
                      className="size-1.5 rounded-full bg-muted"
                      style={{ animation: `typing-dot 1.2s ${d}ms infinite` }}
                    />
                  ))}
                </div>
              </div>
            )}

            {sendError && (
              <Alert
                tone="danger"
                action={
                  failedText && (
                    <Button size="sm" onClick={() => send(failedText, false)}>
                      <RotateCcw /> Try again
                    </Button>
                  )
                }
              >
                {sendError}
              </Alert>
            )}

            {status === "escalated" && (
              <Alert tone="warning" title="Passed to our team" data-testid="escalated-notice">
                A person from our support team will follow up with you shortly. You can keep adding
                details here.
              </Alert>
            )}

            <div ref={bottomRef} />
          </div>

          {/* Refund confirmation */}
          {pending && !sending && (
            <div
              className="border-t border-border bg-accent-soft px-4 py-4 sm:px-6"
              data-testid="pending-confirmation"
            >
              <p className="text-sm">
                <span className="font-semibold">Please confirm: </span>
                {pending.summary}
              </p>
              <div className="mt-2 flex gap-2">
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => send("yes, I confirm")}
                  data-testid="confirm-yes"
                >
                  Yes, confirm
                </Button>
                <Button size="sm" onClick={() => send("no")} data-testid="confirm-no">
                  No, cancel
                </Button>
              </div>
            </div>
          )}

          {/* Composer */}
          <form onSubmit={onSubmit} className="border-t border-border px-4 py-4 sm:px-6">
            <div className="flex items-end gap-2">
              <label htmlFor="chat-input" className="sr-only">
                Message
              </label>
              <Textarea
                id="chat-input"
                ref={inputRef}
                rows={1}
                className="resize-none"
                placeholder={
                  ready ? "Type your message…" : initError ? "Chat is unavailable" : "Connecting…"
                }
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={onKeyDown}
                disabled={!ready}
                data-testid="chat-input"
              />
              <Button
                type="submit"
                variant="primary"
                size="icon"
                disabled={!ready || sending || !input.trim()}
                aria-label="Send message"
                data-testid="chat-send"
              >
                {sending ? <Spinner /> : <ArrowUp />}
              </Button>
            </div>
            <p className="mt-2 flex items-center gap-1.5 text-xs text-muted">
              <Lock className="size-3" aria-hidden />
              Personal details are masked before they reach the AI.
              <span className="hidden sm:inline">
                {" "}
                · <Headset className="inline size-3" aria-hidden /> Ask for a person at any time.
              </span>
            </p>
          </form>
        </section>
      </main>
    </div>
  );
}
