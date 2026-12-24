"use client";

// Customer-facing chat. No login: the tenant comes from the URL slug.
// Flow: load store config -> start a conversation -> exchange messages.

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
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
import TraceChips from "./TraceChips";
import styles from "./chat.module.css";

interface ChatItem {
  id: number;
  role: "user" | "assistant";
  text: string;
  events?: AgentEvent[];
}

const SUGGESTIONS = [
  "Where is my order #1001? My email is jane.doe@example.com",
  "What is your return policy for sale items?",
  "I want a refund of $45 for order #1002, email is jane.doe@example.com",
  "Refund $250 for order #1003, email raj.patel@example.com",
];

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 404) return "This store was not found.";
    return err.message;
  }
  return "Something went wrong. Please try again.";
}

export default function ChatWidget({ tenant }: { tenant: string }) {
  const [config, setConfig] = useState<PublicConfig | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [initError, setInitError] = useState<string | null>(null);

  const [items, setItems] = useState<ChatItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  // The text of a message that failed to send, so "Retry" can resend it.
  const [failedText, setFailedText] = useState<string | null>(null);

  const [status, setStatus] = useState<ConversationStatus>("open");
  const [pending, setPending] = useState<PendingConfirmation | null>(null);

  const nextId = useRef(1);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // --- Start-up: store config only. The conversation is created lazily on the first
  // message, so page views (and React StrictMode's double effects) don't create empty ones.
  const init = useCallback(async () => {
    setInitError(null);
    try {
      const cfg = await getPublicConfig(tenant);
      setConfig(cfg);
    } catch (err) {
      setInitError(errorText(err));
    }
  }, [tenant]);

  useEffect(() => {
    init();
  }, [init]);

  // Keep the newest message in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [items, sending, pending]);

  // --- Sending ---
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
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send(input);
    }
  }

  const ready = !!config && !initError;
  const storeName = config?.name ?? tenant;

  return (
    <div className={styles.shell}>
      <div className={`card ${styles.chat}`}>
        <header className={styles.header}>
          <div className={styles.avatar} aria-hidden>
            {storeName.slice(0, 1).toUpperCase()}
          </div>
          <div className={styles.headerText}>
            <h1 data-testid="store-name">{config ? config.name : "Loading store…"}</h1>
            <span className="muted">AI support assistant</span>
          </div>
          <Link href="/" className={styles.homeLink}>
            SupportPilot
          </Link>
        </header>

        <div className={styles.transcript} aria-live="polite">
          {initError && (
            <div className="alert alert-error" role="alert">
              {initError}{" "}
              <button className="btn btn-sm" onClick={init}>
                Retry
              </button>
            </div>
          )}

          {!initError && !ready && (
            <p className={styles.center}>
              <span className="spinner" /> Connecting…
            </p>
          )}

          {ready && items.length === 0 && (
            <div className={styles.welcome}>
              <p>
                Hi! I can help with orders, returns and refunds for{" "}
                <strong>{storeName}</strong>. Try one of these:
              </p>
              <div className={styles.suggestions}>
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    className={styles.suggestion}
                    onClick={() => send(s)}
                    data-testid="chat-suggestion"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {items.map((m) => (
            <div
              key={m.id}
              className={`${styles.row} ${m.role === "user" ? styles.rowUser : styles.rowAssistant}`}
            >
              <div
                className={`${styles.bubble} ${m.role === "user" ? styles.bubbleUser : styles.bubbleAssistant}`}
                data-testid="chat-message"
                data-role={m.role}
              >
                {m.text}
              </div>
              {m.events && <TraceChips events={m.events} />}
            </div>
          ))}

          {sending && (
            <div className={`${styles.row} ${styles.rowAssistant}`}>
              <div
                className={`${styles.bubble} ${styles.bubbleAssistant} ${styles.typing}`}
                data-testid="chat-loading"
                aria-label="Assistant is typing"
              >
                <span />
                <span />
                <span />
              </div>
            </div>
          )}

          {sendError && (
            <div className="alert alert-error" role="alert">
              {sendError}{" "}
              {failedText && (
                <button className="btn btn-sm" onClick={() => send(failedText, false)}>
                  Retry
                </button>
              )}
            </div>
          )}

          {status === "escalated" && (
            <div className="alert alert-warning" data-testid="escalated-notice">
              This conversation has been passed to our support team. A human
              agent will follow up with you shortly.
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        {pending && !sending && (
          <div className={styles.confirm} data-testid="pending-confirmation">
            <p>
              <strong>Please confirm:</strong> {pending.summary}
            </p>
            <div className={styles.confirmActions}>
              <button
                className="btn btn-primary btn-sm"
                onClick={() => send("yes, I confirm")}
                data-testid="confirm-yes"
              >
                Yes, confirm
              </button>
              <button
                className="btn btn-sm"
                onClick={() => send("no")}
                data-testid="confirm-no"
              >
                No
              </button>
            </div>
          </div>
        )}

        <form className={styles.composer} onSubmit={onSubmit}>
          <label htmlFor="chat-input" className="sr-only">
            Message
          </label>
          <textarea
            id="chat-input"
            ref={inputRef}
            className={`input ${styles.textarea}`}
            rows={1}
            placeholder={ready ? "Type your message…" : "Connecting…"}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={!ready}
            data-testid="chat-input"
          />
          <button
            type="submit"
            className="btn btn-primary"
            disabled={!ready || sending || !input.trim()}
            data-testid="chat-send"
          >
            Send
          </button>
        </form>
      </div>
    </div>
  );
}
