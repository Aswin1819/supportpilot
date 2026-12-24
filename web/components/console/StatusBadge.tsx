// Colour-coded status pill used across the console tables.

const TONE: Record<string, string> = {
  pending: "badge-warning",
  open: "badge-accent",
  escalated: "badge-warning",
  approved: "badge-success",
  resolved: "badge-success",
  closed: "badge",
  rejected: "badge-danger",
  failed: "badge-danger",
};

export default function StatusBadge({ status }: { status: string }) {
  return <span className={`badge ${TONE[status] ?? ""}`}>{status}</span>;
}
