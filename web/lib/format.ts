// Small display helpers shared by the chat widget and the console.

/**
 * Decimal places a currency is priced in, from the browser's own ISO 4217 data:
 * 0 for JPY and KRW, 3 for KWD and BHD, 2 for most others.
 */
export function currencyDecimals(currency = "USD"): number {
  try {
    return (
      new Intl.NumberFormat("en", {
        style: "currency",
        currency: currency.toUpperCase(),
      }).resolvedOptions().maximumFractionDigits ?? 2
    );
  } catch {
    return 2;
  }
}

/**
 * Format an integer amount of minor units as a currency string. Minor units depend on the
 * currency: 4550 is $45.50, but 1500 is ¥1,500 (yen has no cents) and 1250 is 1.250 KWD.
 */
export function formatCents(minor: number, currency = "USD"): string {
  const places = currencyDecimals(currency);
  const major = minor / 10 ** places;
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency.toUpperCase(),
      minimumFractionDigits: places,
      maximumFractionDigits: places,
    }).format(major);
  } catch {
    // Unknown currency code: fall back to a plain number + code.
    return `${major.toFixed(places)} ${currency}`;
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
