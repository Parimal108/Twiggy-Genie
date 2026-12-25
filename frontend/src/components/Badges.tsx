import type { Diet, OrderStatus, VegType } from "../types/api";

export function VegDot({ vegType }: { vegType: VegType }) {
  const color =
    vegType === "veg"
      ? "border-safe text-safe"
      : vegType === "egg"
        ? "border-warn text-warn"
        : "border-danger text-danger";
  const dot =
    vegType === "veg" ? "bg-safe" : vegType === "egg" ? "bg-warn" : "bg-danger";
  return (
    <span
      title={vegType}
      className={`inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[3px] border ${color}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
    </span>
  );
}

export function DietBadge({ diet }: { diet: Diet }) {
  const styles: Record<Diet, string> = {
    veg: "bg-safe-soft text-safe border-safe/20",
    jain: "bg-safe-soft text-safe border-safe/30",
    eggetarian: "bg-warn-soft text-warn border-warn/25",
    nonveg: "bg-spice-soft text-spice-dark border-spice/25",
  };
  const labels: Record<Diet, string> = {
    veg: "Veg",
    jain: "Jain",
    eggetarian: "Eggetarian",
    nonveg: "Non-Veg",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium ${styles[diet]}`}
    >
      {labels[diet]}
    </span>
  );
}

export function StatusBadge({ status }: { status: OrderStatus }) {
  const style =
    status === "CANCELLED"
      ? "bg-danger-soft text-danger border-danger/20"
      : status === "DELIVERED"
        ? "bg-safe-soft text-safe border-safe/20"
        : "bg-spice-soft text-spice-dark border-spice/20";
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wide ${style}`}
    >
      {status.replace(/_/g, " ")}
    </span>
  );
}
