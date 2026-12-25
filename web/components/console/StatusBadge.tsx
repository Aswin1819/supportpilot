// Colour-coded status pill used across the console.

import { Badge, type BadgeTone } from "@/components/ui/badge";

const TONE: Record<string, BadgeTone> = {
  pending: "warning",
  open: "info",
  escalated: "warning",
  approved: "success",
  executed: "success",
  resolved: "success",
  closed: "neutral",
  rejected: "danger",
  failed: "danger",
};

const LABEL: Record<string, string> = {
  pending: "Waiting for approval",
  escalated: "Escalated",
};

export default function StatusBadge({
  status,
  short = false,
}: {
  status: string;
  short?: boolean;
}) {
  const label = short ? status : (LABEL[status] ?? status);
  return (
    <Badge tone={TONE[status] ?? "neutral"}>{label.charAt(0).toUpperCase() + label.slice(1)}</Badge>
  );
}
