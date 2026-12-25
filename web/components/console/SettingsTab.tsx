"use client";

// Store policy settings (admin only). The auto-refund limit is stored in cents by
// the API but edited here in major units (e.g. dollars).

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

export default function SettingsTab() {
  const { authed } = useConsole();
  const { data, setData, error, loading } = useApiData(getSettings, []);

  // Form fields are strings so the user can type freely; they are validated on save.
  const [limit, setLimit] = useState("");
  const [currency, setCurrency] = useState("");
  const [maxRefunds, setMaxRefunds] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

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
    if (!Number.isFinite(limitNum) || limitNum < 0 || limitNum > 10_000) {
      return setMessage({ ok: false, text: "Enter an auto-refund limit between 0 and 10,000." });
    }
    if (!Number.isInteger(maxNum) || maxNum < 0 || maxNum > 10) {
      return setMessage({ ok: false, text: "Max refunds must be a whole number from 0 to 10." });
    }
    if (!/^[A-Z]{3}$/.test(cur)) {
      return setMessage({ ok: false, text: "Currency must be a 3-letter code, for example USD." });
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
              <Label htmlFor="settings-limit">
                Auto-refund limit ({currency || data.currency})
              </Label>
              <Input
                id="settings-limit"
                type="number"
                inputMode="decimal"
                min="0"
                step="0.01"
                value={limit}
                onChange={(e) => setLimit(e.target.value)}
                aria-describedby="settings-limit-help"
                data-testid="settings-limit"
              />
              <p id="settings-limit-help" className="text-sm text-muted">
                Refunds up to this amount are issued after the customer confirms. Larger ones wait
                for approval. Currently {formatCents(data.auto_refund_limit_cents, data.currency)}.
              </p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="settings-currency">Currency</Label>
              <Input
                id="settings-currency"
                className="w-28 uppercase"
                maxLength={3}
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
                data-testid="settings-currency"
              />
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
                aria-describedby="settings-max-help"
                data-testid="settings-max-refunds"
              />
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
