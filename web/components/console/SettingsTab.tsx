"use client";

// Store policy settings (admin only). The auto-refund limit is stored in US cents by
// the API but edited here in dollars. Orders in other currencies (yen, dinar, ...) are
// checked against this limit converted at a fixed rate (backend/supportpilot/money.py).
// The store currency comes from the shop and is shown read-only.

import { Save } from "lucide-react";
import { useEffect, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/field";
import { Loading } from "@/components/ui/states";
import { getSettings, updateSettings } from "@/lib/api";
import { formatCents } from "@/lib/format";
import { RedirectingToLogin, describeError, useApiData, useConsole } from "./ConsoleContext";
import SectionHeader from "./SectionHeader";

const FORBIDDEN = "You need the admin role to change store settings.";

type Field = "limit" | "currency" | "max";
const FIELD_IDS: Record<Field, string> = {
  limit: "settings-limit",
  currency: "settings-currency",
  max: "settings-max",
};

function FieldError({ id, text }: { id: string; text?: string }) {
  if (!text) return null;
  return (
    <p id={id} className="text-sm font-medium text-danger">
      {text}
    </p>
  );
}

/** aria-describedby that names the help text and, when present, the error. */
function describedBy(...ids: (string | false | undefined)[]) {
  return ids.filter(Boolean).join(" ") || undefined;
}

export default function SettingsTab() {
  const { authed } = useConsole();
  const { data, setData, error, loading } = useApiData(getSettings, []);

  // Form fields are strings so the user can type freely; they are validated on save.
  const [limit, setLimit] = useState("");
  const [currency, setCurrency] = useState("");
  const [maxRefunds, setMaxRefunds] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  // Validation errors are shown under the field they belong to.
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, string>>>({});

  // Populate the form whenever fresh settings arrive.
  useEffect(() => {
    if (!data) return;
    /* eslint-disable react-hooks/set-state-in-effect -- sync form with loaded data */
    setLimit((data.auto_refund_limit_cents / 100).toFixed(2));
    setCurrency(data.currency);
    setMaxRefunds(String(data.max_refunds_per_conversation));
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [data]);

  async function onSave(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);

    const limitNum = Number(limit);
    const maxNum = Number(maxRefunds);
    const cur = currency.trim().toUpperCase();
    const errors: Partial<Record<Field, string>> = {};
    if (limit.trim() === "" || !Number.isFinite(limitNum) || limitNum < 0 || limitNum > 10_000) {
      errors.limit = "Enter an auto-refund limit between 0 and 10,000.";
    }
    if (!/^[A-Z]{3}$/.test(cur)) {
      errors.currency = "Use a 3-letter currency code, for example USD.";
    }
    if (maxRefunds.trim() === "" || !Number.isInteger(maxNum) || maxNum < 0 || maxNum > 10) {
      errors.max = "Enter a whole number from 0 to 10.";
    }
    setFieldErrors(errors);
    const first = (Object.keys(FIELD_IDS) as Field[]).find((f) => errors[f]);
    if (first) {
      document.getElementById(FIELD_IDS[first])?.focus();
      return;
    }

    setSaving(true);
    try {
      const updated = await authed((t) =>
        updateSettings(t, {
          auto_refund_limit_cents: Math.round(limitNum * 100),
          currency: cur,
          max_refunds_per_conversation: maxNum,
        }),
      );
      setData(updated);
      setMessage({ ok: true, text: "Settings saved. New conversations use them right away." });
    } catch (err) {
      if (!(err instanceof RedirectingToLogin)) {
        setMessage({ ok: false, text: describeError(err, FORBIDDEN) });
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <SectionHeader
        title="Store settings"
        description="Refund rules the assistant must follow for this store."
      />
      {error ? (
        <Alert tone="danger" title="Couldn't load settings">
          {describeError(error, FORBIDDEN)}
        </Alert>
      ) : loading || !data ? (
        <Loading />
      ) : (
        <Card className="max-w-xl">
          <form className="space-y-6 p-6" onSubmit={onSave} noValidate>
            <div className="space-y-2">
              <Label htmlFor="settings-limit">Auto-refund limit (USD)</Label>
              <Input
                id="settings-limit"
                type="number"
                inputMode="decimal"
                min="0"
                step="0.01"
                value={limit}
                onChange={(e) => setLimit(e.target.value)}
                aria-invalid={!!fieldErrors.limit}
                aria-describedby={describedBy(
                  fieldErrors.limit && "settings-limit-error",
                  "settings-limit-help",
                )}
                data-testid="settings-limit"
              />
              <FieldError id="settings-limit-error" text={fieldErrors.limit} />
              <p id="settings-limit-help" className="text-sm text-muted">
                Refunds up to this amount are issued after the customer confirms. Larger ones wait
                for approval. Currently {formatCents(data.auto_refund_limit_cents, "USD")}, set in
                US dollars; orders in other currencies use it converted at a fixed rate.
              </p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="settings-currency">Store currency</Label>
              <Input
                id="settings-currency"
                className="w-28 bg-surface-muted text-muted uppercase"
                maxLength={3}
                value={currency}
                readOnly
                aria-readonly="true"
                aria-invalid={!!fieldErrors.currency}
                aria-describedby={describedBy(
                  fieldErrors.currency && "settings-currency-error",
                  "settings-currency-help",
                )}
                data-testid="settings-currency"
              />
              <FieldError id="settings-currency-error" text={fieldErrors.currency} />
              <p id="settings-currency-help" className="text-sm text-muted">
                Comes from the shop, so it is not edited here. Amounts use its own decimals (none
                for yen, three for dinars).
              </p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="settings-max">Max refunds per conversation</Label>
              <Input
                id="settings-max"
                className="w-28"
                type="number"
                min="0"
                step="1"
                value={maxRefunds}
                onChange={(e) => setMaxRefunds(e.target.value)}
                aria-invalid={!!fieldErrors.max}
                aria-describedby={describedBy(
                  fieldErrors.max && "settings-max-error",
                  "settings-max-help",
                )}
                data-testid="settings-max-refunds"
              />
              <FieldError id="settings-max-error" text={fieldErrors.max} />
              <p id="settings-max-help" className="text-sm text-muted">
                Stops one chat from issuing many small refunds.
              </p>
            </div>
            {message && <Alert tone={message.ok ? "success" : "danger"}>{message.text}</Alert>}
            <Button variant="primary" disabled={saving} data-testid="settings-save">
              <Save /> {saving ? "Saving…" : "Save settings"}
            </Button>
          </form>
        </Card>
      )}
    </section>
  );
}
