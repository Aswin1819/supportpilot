// Typed client for the SupportPilot backend API.
//
// Two groups of endpoints:
//  - Public (customer chat): scoped by tenant slug in the URL, no auth.
//  - Staff (console): tenant comes from the bearer token; every call sends
//    `Authorization: Bearer <access token>`.
//
// All API errors are JSON `{detail: string}`; we surface them as ApiError so
// callers can branch on the HTTP status (401 -> re-login, 403 -> role message).

import { API_URL } from "./config";

// ---------- Types: public chat ----------

export interface PublicConfig {
  slug: string;
  name: string;
  auto_refund_limit_cents: number;
  currency: string;
}

export interface ToolCallEvent {
  type: "tool_call";
  name: string;
  input: Record<string, unknown>;
  ok: boolean;
  summary: string;
}

export interface GuardrailEvent {
  type: "guardrail";
  name: string;
  detail: string;
}

export type AgentEvent = ToolCallEvent | GuardrailEvent;

export interface PendingConfirmation {
  action: string;
  summary: string;
}

export type ConversationStatus = "open" | "escalated";

export interface MessageReply {
  reply: string;
  status: ConversationStatus;
  pending_confirmation: PendingConfirmation | null;
  events: AgentEvent[];
}

// ---------- Types: staff console ----------

export type Role = "agent" | "supervisor" | "admin";

export interface Me {
  sub: string;
  username: string;
  name: string;
  email: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  roles: Role[];
}

export type ApprovalStatus = "pending" | "approved" | "rejected";
export type ApprovalFilter = ApprovalStatus | "all";

export interface Approval {
  id: string;
  conversation_id: string;
  order_name: string;
  amount_cents: number;
  currency: string;
  reason: string;
  status: ApprovalStatus;
  requested_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  stripe_refund_id: string | null;
  /** Approval SLA, computed by the API: a waiting request older than sla_hours is overdue. */
  sla_hours: number;
  due_at: string;
  age_hours: number;
  overdue: boolean;
  escalated_at: string | null;
  escalated_by: string | null;
  escalation_note: string | null;
}

export interface ConversationSummary {
  id: string;
  status: string;
  channel: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  last_message: string | null;
}

export interface ConversationMessage {
  role: "user" | "assistant" | "tool";
  content: string;
  created_at: string;
  tool_name?: string;
}

export interface ConversationDetail {
  id: string;
  status: string;
  created_at: string;
  messages: ConversationMessage[];
}

export interface Handoff {
  id: string;
  conversation_id: string;
  reason: string;
  status: string;
  created_at: string;
}

export interface AuditEntry {
  id: string;
  at: string;
  actor_type: string;
  actor_id: string | null;
  action: string;
  conversation_id: string | null;
  detail: Record<string, unknown>;
}

export interface TenantSettings {
  auto_refund_limit_cents: number;
  currency: string;
  max_refunds_per_conversation: number;
}

// ---------- Error handling ----------

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

// IDs and slugs go into URL paths; encode them so odd values can't change
// the path structure.
const seg = (v: string | number) => encodeURIComponent(String(v));

async function request<T>(
  path: string,
  options: { method?: string; body?: unknown; token?: string } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.token) headers["Authorization"] = `Bearer ${options.token}`;

  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    // fetch only rejects on network failure / CORS block.
    throw new ApiError(0, "Could not reach the SupportPilot API.");
  }

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data && typeof data.detail === "string") message = data.detail;
    } catch {
      /* non-JSON error body: keep the generic message */
    }
    throw new ApiError(res.status, message);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---------- Public chat endpoints ----------

export function getPublicConfig(tenant: string) {
  return request<PublicConfig>(`/v1/tenants/${seg(tenant)}/public-config`);
}

export function createConversation(tenant: string) {
  return request<{ conversation_id: string }>(`/v1/tenants/${seg(tenant)}/conversations`, {
    method: "POST",
    body: {},
  });
}

export function sendMessage(tenant: string, conversationId: string, text: string) {
  return request<MessageReply>(
    `/v1/tenants/${seg(tenant)}/conversations/${seg(conversationId)}/messages`,
    { method: "POST", body: { text } },
  );
}

// ---------- Staff console endpoints (bearer token) ----------

export function getMe(token: string) {
  return request<Me>("/v1/me", { token });
}

export function listApprovals(token: string, status: ApprovalFilter) {
  return request<Approval[]>(`/v1/approvals?status=${seg(status)}`, { token });
}

export function decideApproval(
  token: string,
  id: string,
  decision: "approve" | "reject",
  note: string,
) {
  return request<Approval>(`/v1/approvals/${seg(id)}/${decision}`, {
    method: "POST",
    body: { note },
    token,
  });
}

/** Flag a waiting refund request for a manager (any staff role). */
export function escalateApproval(token: string, id: string, note: string) {
  return request<Approval>(`/v1/approvals/${seg(id)}/escalate`, {
    method: "POST",
    body: { note },
    token,
  });
}

export function listConversations(token: string) {
  return request<ConversationSummary[]>("/v1/conversations", { token });
}

export function getConversation(token: string, id: string) {
  return request<ConversationDetail>(`/v1/conversations/${seg(id)}`, { token });
}

export function listHandoffs(token: string) {
  return request<Handoff[]>("/v1/handoffs", { token });
}

export function listAudit(token: string, limit = 200) {
  return request<AuditEntry[]>(`/v1/audit?limit=${limit}`, { token });
}

export function getSettings(token: string) {
  return request<TenantSettings>("/v1/settings", { token });
}

export function updateSettings(token: string, settings: TenantSettings) {
  return request<TenantSettings>("/v1/settings", {
    method: "PUT",
    body: settings,
    token,
  });
}
