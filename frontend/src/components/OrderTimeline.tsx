import { useEffect, useRef, useState } from "react";
import { Check, Clock, MapPin, Radio, XCircle } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { streamSse } from "../lib/sse";
import { ORDER_LIFECYCLE, type Order } from "../types/api";
import { StatusBadge } from "./Badges";

interface OrderTimelineProps {
  orderId: string;
  initialOrder?: Order | null;
  compact?: boolean;
  onOrderUpdate?: (order: Order) => void;
}

const isTerminal = (status: Order["status"]): boolean =>
  status === "DELIVERED" || status === "CANCELLED";

export function OrderTimeline({
  orderId,
  initialOrder = null,
  compact = false,
  onOrderUpdate,
}: OrderTimelineProps) {
  const [order, setOrder] = useState<Order | null>(initialOrder);
  const [streaming, setStreaming] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onOrderUpdateRef = useRef(onOrderUpdate);
  useEffect(() => {
    onOrderUpdateRef.current = onOrderUpdate;
  }, [onOrderUpdate]);

  const initialTerminal = initialOrder ? isTerminal(initialOrder.status) : false;

  useEffect(() => {
    if (initialTerminal) return;
    let active = true;
    const controller = new AbortController();

    const runLoop = async (): Promise<void> => {
      while (active && !controller.signal.aborted) {
        let shouldReconnect = false;
        let finished = false;
        setStreaming(true);
        try {
          await streamSse(
            `/api/v1/orders/${encodeURIComponent(orderId)}/stream`,
            { method: "GET", signal: controller.signal },
            (ev) => {
              if (!active) return;
              if (ev.event === "order_status") {
                const next = ev.data as unknown as Order;
                setOrder(next);
                onOrderUpdateRef.current?.(next);
                if (isTerminal(next.status)) finished = true;
              } else if (ev.event === "done") {
                finished = true;
              } else if (ev.event === "reconnect") {
                shouldReconnect = true;
              } else if (ev.event === "error") {
                setError("Temporary live tracking error.");
                finished = true;
              }
            }
          );
        } catch (err) {
          if (!active || controller.signal.aborted) return;
          setError(err instanceof Error ? err.message : "Live tracking disconnected");
          finished = true;
        } finally {
          if (active) setStreaming(false);
        }

        if (finished || !shouldReconnect) break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
    };

    void runLoop();
    return () => {
      active = false;
      controller.abort();
    };
  }, [orderId, initialTerminal]);

  const handleCancel = async (): Promise<void> => {
    if (!order || !order.can_cancel) return;
    setCancelling(true);
    setError(null);
    try {
      const updated = await api.cancelOrder(order.order_id, "Cancelled from Genie app");
      setOrder(updated);
      onOrderUpdateRef.current?.(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not cancel order.");
    } finally {
      setCancelling(false);
    }
  };

  if (!order) {
    return (
      <div className="rounded-2xl border border-border-subtle bg-surface p-4 text-xs text-ink-muted">
        {error ? (
          <span className="text-danger">{error}</span>
        ) : (
          <span className="flex items-center gap-2">
            <Radio className="h-3.5 w-3.5 animate-pulse text-spice" />
            Connecting to live order stream…
          </span>
        )}
      </div>
    );
  }

  const currentIdx = order.status === "CANCELLED" ? -1 : ORDER_LIFECYCLE.indexOf(order.status);

  return (
    <div className="rounded-2xl border border-border-subtle bg-surface p-4 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs font-semibold text-ink">{order.order_id}</span>
            {streaming && !isTerminal(order.status) && (
              <span className="inline-flex items-center gap-1 rounded-full bg-safe-soft px-2 py-0.5 text-[10px] font-semibold text-safe">
                <Radio className="h-2.5 w-2.5 animate-pulse" />
                LIVE
              </span>
            )}
          </div>
          <p className="mt-0.5 text-sm font-semibold text-ink">{order.restaurant_name}</p>
        </div>
        <StatusBadge status={order.status} />
      </div>

      {order.status === "CANCELLED" ? (
        <div className="mt-3 flex items-center gap-2 rounded-xl border border-danger/20 bg-danger-soft px-3 py-2 text-xs text-danger">
          <XCircle className="h-4 w-4 shrink-0" />
          <span>Order cancelled{order.cancel_reason ? `: ${order.cancel_reason}` : "."}</span>
        </div>
      ) : (
        <div className="mt-4 grid grid-cols-5 gap-1.5">
          {ORDER_LIFECYCLE.map((step, idx) => {
            const done = idx <= currentIdx;
            const activeStep = idx === currentIdx;
            return (
              <div key={step} className="flex flex-col items-center text-center">
                <div
                  className={`flex h-6 w-6 items-center justify-center rounded-full border text-[10px] font-bold transition-colors ${
                    done
                      ? "border-spice bg-spice text-white"
                      : "border-border-subtle bg-surface-muted text-ink-muted"
                  } ${activeStep ? "ring-2 ring-spice/30" : ""}`}
                >
                  {done ? <Check className="h-3.5 w-3.5" /> : idx + 1}
                </div>
                <span
                  className={`mt-1 text-[9.5px] leading-tight ${
                    done ? "font-semibold text-ink" : "text-ink-muted"
                  }`}
                >
                  {step.replace(/_/g, " ")}
                </span>
              </div>
            );
          })}
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3 text-xs text-ink-muted">
        <div className="flex flex-wrap items-center gap-3">
          <span className="flex items-center gap-1">
            <Clock className="h-3.5 w-3.5" />
            ETA {order.eta_minutes} min
          </span>
          <span className="flex items-center gap-1">
            <MapPin className="h-3.5 w-3.5" />
            {order.delivery_address.address_text}
          </span>
        </div>
        <span className="font-semibold text-ink">₹{order.total_inr}</span>
      </div>

      {!compact && (
        <div className="mt-3 space-y-1 border-t border-border-subtle pt-3 text-xs text-ink-muted">
          {order.items.map((item) => (
            <div key={item.dish_id} className="flex justify-between">
              <span>
                {item.quantity}× {item.name}{" "}
                <span className="font-mono text-[10px]">({item.dish_id})</span>
              </span>
              <span>₹{item.line_total}</span>
            </div>
          ))}
        </div>
      )}

      {error && <p className="mt-2 text-xs text-danger">{error}</p>}

      {order.can_cancel && (
        <div className="mt-3 flex justify-end">
          <button
            type="button"
            disabled={cancelling}
            onClick={() => void handleCancel()}
            className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-1.5 text-xs font-semibold text-danger transition hover:bg-danger/10 disabled:opacity-50"
          >
            {cancelling ? "Cancelling…" : "Cancel order"}
          </button>
        </div>
      )}
    </div>
  );
}
