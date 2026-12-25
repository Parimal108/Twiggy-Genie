import { useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, ShieldAlert, Wrench } from "lucide-react";
import type { ToolTraceEntry } from "../types/api";

export function ToolTraceCard({ entries }: { entries: ToolTraceEntry[] }) {
  const [open, setOpen] = useState(entries.some((e) => e.status === "blocked"));
  if (entries.length === 0) return null;

  const blockedCount = entries.filter((e) => e.status === "blocked").length;

  return (
    <div className="mt-2 rounded-xl border border-border-subtle bg-canvas/80 text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left font-medium text-ink-muted hover:text-ink"
      >
        <span className="flex items-center gap-1.5">
          <Wrench className="h-3.5 w-3.5 text-spice" />
          <span>
            {entries.length} MCP tool {entries.length === 1 ? "call" : "calls"}
          </span>
          {blockedCount > 0 ? (
            <span className="ml-1 inline-flex items-center gap-1 rounded-full bg-danger-soft px-2 py-0.5 text-[11px] font-semibold text-danger">
              <ShieldAlert className="h-3 w-3" />
              {blockedCount} blocked
            </span>
          ) : (
            <span className="ml-1 inline-flex items-center gap-1 rounded-full bg-safe-soft px-2 py-0.5 text-[11px] font-semibold text-safe">
              <CheckCircle2 className="h-3 w-3" />
              all ok
            </span>
          )}
        </span>
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      </button>

      {open && (
        <div className="divide-y divide-border-subtle border-t border-border-subtle">
          {entries.map((entry) => (
            <div key={entry.call_id} className="space-y-1.5 px-3 py-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <code className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-ink">
                    {entry.name}
                  </code>
                  {entry.status === "blocked" ? (
                    <span className="rounded-full bg-danger-soft px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-danger">
                      BLOCKED · {entry.error_code ?? "ERROR"}
                    </span>
                  ) : entry.status === "running" ? (
                    <span className="rounded-full bg-warn-soft px-2 py-0.5 text-[10px] font-semibold uppercase text-warn">
                      running…
                    </span>
                  ) : (
                    <span className="rounded-full bg-safe-soft px-2 py-0.5 text-[10px] font-semibold uppercase text-safe">
                      OK
                    </span>
                  )}
                </div>
                {entry.latency_ms !== undefined && (
                  <span className="font-mono text-[10px] text-ink-muted">
                    {entry.latency_ms.toFixed(0)} ms
                  </span>
                )}
              </div>

              {Object.keys(entry.arguments).length > 0 && (
                <pre className="overflow-x-auto rounded-lg bg-surface p-2 font-mono text-[10.5px] leading-relaxed text-ink-muted">
                  {JSON.stringify(entry.arguments, null, 2)}
                </pre>
              )}

              {entry.status === "blocked" && entry.error_message && (
                <p className="rounded-lg border border-danger/20 bg-danger-soft px-2.5 py-1.5 text-[11px] text-danger">
                  {entry.error_message}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
