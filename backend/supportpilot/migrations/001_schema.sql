-- SupportPilot schema with tenant isolation enforced by Postgres row-level security (RLS).
--
-- Model: every tenant-owned row carries tenant_id. The application connects as
-- `supportpilot_app` (NOSUPERUSER, NOBYPASSRLS) and, inside each transaction, runs
--   SELECT set_config('app.tenant_id', '<uuid>', true)   -- true = transaction-local
-- Policies compare tenant_id to that setting. If the setting is missing, the comparison is
-- NULL and no rows are visible: forgetting to set the tenant fails closed, not open.
-- FORCE ROW LEVEL SECURITY makes the policies apply even to the table owner.

-- gen_random_uuid() is built into Postgres 13+, no extension needed.

CREATE OR REPLACE FUNCTION current_tenant_id() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('app.tenant_id', true), '')::uuid
$$;

CREATE TABLE IF NOT EXISTS tenants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug text UNIQUE NOT NULL,
  name text NOT NULL,
  currency text NOT NULL DEFAULT 'usd',
  auto_refund_limit_cents integer NOT NULL DEFAULT 10000 CHECK (auto_refund_limit_cents >= 0),
  max_refunds_per_conversation integer NOT NULL DEFAULT 1 CHECK (max_refunds_per_conversation >= 0),
  return_window_days integer NOT NULL DEFAULT 30,
  store_fixture text NOT NULL,          -- which seeded fake store / real store config this tenant uses
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS conversations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  channel text NOT NULL DEFAULT 'web',
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'escalated', 'closed')),
  state jsonb NOT NULL DEFAULT '{}'::jsonb,   -- guardrail state: pending confirmation, counters
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Messages are stored exactly as the LLM saw them: already PII-redacted.
CREATE TABLE IF NOT EXISTS messages (
  id bigserial PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  conversation_id uuid NOT NULL REFERENCES conversations(id),
  role text NOT NULL CHECK (role IN ('user', 'assistant')),
  content jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conv_idx ON messages (conversation_id, id);

-- Raw PII values behind redaction tokens (<EMAIL_1>), encrypted at the application layer.
CREATE TABLE IF NOT EXISTS pii_vault (
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  conversation_id uuid NOT NULL REFERENCES conversations(id),
  token text NOT NULL,
  ciphertext text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (conversation_id, token)
);

CREATE TABLE IF NOT EXISTS refunds (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  conversation_id uuid REFERENCES conversations(id),
  order_id text NOT NULL,
  order_name text NOT NULL,
  payment_ref text NOT NULL,          -- Stripe PaymentIntent id
  amount_cents integer NOT NULL CHECK (amount_cents > 0),
  currency text NOT NULL,
  reason text NOT NULL,
  requires_approval boolean NOT NULL,
  status text NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'executed', 'failed')),
  idempotency_key text NOT NULL UNIQUE,
  requested_at timestamptz NOT NULL DEFAULT now(),
  decided_by text,
  decided_at timestamptz,
  decision_note text,
  stripe_refund_id text
);
CREATE INDEX IF NOT EXISTS refunds_tenant_status_idx ON refunds (tenant_id, status);

CREATE TABLE IF NOT EXISTS handoffs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  conversation_id uuid REFERENCES conversations(id),
  reason text NOT NULL,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Append-only audit trail: the app role gets INSERT + SELECT only (see grants below).
CREATE TABLE IF NOT EXISTS audit_events (
  id bigserial PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor_type text NOT NULL CHECK (actor_type IN ('customer', 'agent_llm', 'staff', 'system', 'mcp')),
  actor_id text,
  action text NOT NULL,
  conversation_id uuid,
  detail jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS audit_tenant_at_idx ON audit_events (tenant_id, at DESC);

-- ---------------------------------------------------------------- RLS
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['conversations', 'messages', 'pii_vault', 'refunds', 'handoffs', 'audit_events']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    -- USING filters reads/updates/deletes; WITH CHECK rejects writes into another tenant.
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
      'WITH CHECK (tenant_id = current_tenant_id())', t);
  END LOOP;
END $$;

-- tenants: RLS enabled but deliberately NOT forced, so the table owner (the migration role)
-- can still read it inside the SECURITY DEFINER function below. The app role is not the owner.
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_self ON tenants;
CREATE POLICY tenant_self ON tenants USING (id = current_tenant_id()) WITH CHECK (id = current_tenant_id());

-- Public entry point: resolve a slug to a tenant id *before* a tenant is set. SECURITY DEFINER
-- runs as the owner, but it returns only the id, never other tenants' rows.
CREATE OR REPLACE FUNCTION resolve_tenant(p_slug text) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT id FROM tenants WHERE slug = p_slug
$$;

-- ---------------------------------------------------------------- grants
GRANT USAGE ON SCHEMA public TO supportpilot_app;
GRANT SELECT, UPDATE ON tenants TO supportpilot_app;
GRANT SELECT, INSERT, UPDATE ON conversations, refunds, handoffs TO supportpilot_app;
GRANT SELECT, INSERT ON messages, pii_vault, audit_events TO supportpilot_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM supportpilot_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO supportpilot_app;
GRANT EXECUTE ON FUNCTION resolve_tenant(text), current_tenant_id() TO supportpilot_app;
