-- Approval SLA (docs/DECISIONS.md D18). Idempotent: every migration file runs on each start.
--
-- A refund above the auto-refund limit waits in the approval queue. The customer is told
-- "usually within 1 business day", so a request older than the tenant's SLA is overdue:
-- the console flags it and sorts it first, and any staff member can escalate it to a manager.

ALTER TABLE tenants ADD COLUMN IF NOT EXISTS approval_sla_hours integer NOT NULL DEFAULT 24;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tenants_approval_sla_hours_check') THEN
    ALTER TABLE tenants ADD CONSTRAINT tenants_approval_sla_hours_check
      CHECK (approval_sla_hours BETWEEN 1 AND 720);
  END IF;
END $$;

ALTER TABLE refunds ADD COLUMN IF NOT EXISTS escalated_at timestamptz;
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS escalated_by text;
ALTER TABLE refunds ADD COLUMN IF NOT EXISTS escalation_note text;

-- The queue is read oldest-first per tenant.
CREATE INDEX IF NOT EXISTS refunds_tenant_pending_age_idx
  ON refunds (tenant_id, requested_at) WHERE status = 'pending';
