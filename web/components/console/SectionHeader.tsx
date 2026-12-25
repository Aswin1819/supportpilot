import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";

/** Title, one-line description and actions at the top of each console tab. */
export default function SectionHeader({
  title,
  description,
  onRefresh,
  loading,
  children,
}: {
  title: string;
  description?: string;
  onRefresh?: () => void;
  loading?: boolean;
  children?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
        {description && <p className="mt-1 text-sm text-muted">{description}</p>}
      </div>
      <div className="flex items-center gap-2">
        {children}
        {onRefresh && (
          <Button size="sm" onClick={onRefresh} disabled={loading} aria-label="Refresh">
            <RefreshCw className={loading ? "animate-spin" : undefined} />
            <span className="hidden sm:inline">Refresh</span>
          </Button>
        )}
      </div>
    </div>
  );
}
