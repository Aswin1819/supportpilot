// Small display helpers shared by the chat widget and the console.

/** Format an integer amount of minor units (cents) as a currency string. */
export function formatCents(cents: number, currency = "USD"): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency.toUpperCase(),
    }).format(cents / 100);
  } catch {
    // Unknown currency code: fall back to a plain number + code.
    return `${(cents / 100).toFixed(2)} ${currency}`;
  }
}

/** Format an ISO timestamp for tables; returns "—" for empty values. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}
