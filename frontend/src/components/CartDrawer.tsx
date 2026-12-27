import { useState } from "react";
import { AlertTriangle, Clock, Minus, Plus, ShoppingBag, Trash2 } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { Cart, Order, PreviewOrder } from "../types/api";
import { VegDot } from "./Badges";
import { OrderTimeline } from "./OrderTimeline";

interface CartDrawerProps {
  cart: Cart | null;
  activeOrderId: string | null;
  onCartChange: (cart: Cart) => void;
  onOrderPlaced: (order: Order) => void;
  onClearActiveOrder: () => void;
}

export function CartDrawer({
  cart,
  activeOrderId,
  onCartChange,
  onOrderPlaced,
  onClearActiveOrder,
}: CartDrawerProps) {
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<PreviewOrder | null>(null);
  const [hvAcknowledged, setHvAcknowledged] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runAction = async (fn: () => Promise<Cart>): Promise<void> => {
    setBusy(true);
    setError(null);
    setPreview(null);
    setHvAcknowledged(false);
    try {
      const next = await fn();
      onCartChange(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Cart action failed.");
    } finally {
      setBusy(false);
    }
  };

  const handlePreview = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    setHvAcknowledged(false);
    try {
      const res = await api.previewOrder();
      setPreview(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not preview order.");
    } finally {
      setBusy(false);
    }
  };

  const handlePlace = async (): Promise<void> => {
    if (!preview) return;
    if (preview.requires_high_value_ack && !hvAcknowledged) {
      setHvAcknowledged(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const order = await api.placeOrder(
        preview.confirmation_id,
        preview.requires_high_value_ack && hvAcknowledged
      );
      setPreview(null);
      setHvAcknowledged(false);
      onOrderPlaced(order);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not place order.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="flex h-full flex-col border-l border-border-subtle bg-surface">
      <div className="flex items-center justify-between border-b border-border-subtle px-5 py-4">
        <div className="flex items-center gap-2">
          <ShoppingBag className="h-4 w-4 text-spice" />
          <h2 className="text-sm font-semibold text-ink">
            {activeOrderId && (!cart || cart.items.length === 0) ? "Live order" : "Live cart"}
          </h2>
        </div>
        {cart && cart.items.length > 0 && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.clearCart())}
            className="text-xs font-medium text-ink-muted hover:text-danger disabled:opacity-50"
          >
            Clear
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-5 py-4">
        {error && (
          <div className="mb-3 rounded-xl border border-danger/25 bg-danger-soft px-3 py-2 text-xs text-danger">
            {error}
          </div>
        )}

        {activeOrderId && (!cart || cart.items.length === 0) ? (
          <div className="space-y-3">
            <OrderTimeline orderId={activeOrderId} />
            <button
              type="button"
              onClick={onClearActiveOrder}
              className="w-full rounded-xl border border-border-subtle px-3 py-2 text-xs font-medium text-ink-muted hover:bg-surface-muted"
            >
              Dismiss tracker
            </button>
          </div>
        ) : !cart || cart.items.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center py-12 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-surface-muted text-ink-muted">
              <ShoppingBag className="h-6 w-6" />
            </div>
            <p className="mt-3 text-sm font-semibold text-ink">Your cart is empty</p>
            <p className="mt-1 max-w-[220px] text-xs text-ink-muted">
              Ask Genie to find dishes matching your diet & allergies, and items will appear here
              live.
            </p>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-xl bg-surface-muted px-3 py-2.5">
              <p className="text-sm font-semibold text-ink">{cart.restaurant_name}</p>
              <div className="mt-1 flex items-center gap-3 text-xs text-ink-muted">
                <span className="font-mono">
                  {cart.restaurant_id}
                  {cart.restaurant_city ? ` · ${cart.restaurant_city}` : ""}
                </span>
                {cart.eta_minutes !== null && (
                  <span className="flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    {cart.eta_minutes} min
                  </span>
                )}
              </div>
            </div>

            {cart.high_value_order && (
              <div className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warn-soft px-3 py-2.5 text-xs text-warn">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  Order exceeds <strong>₹2,000</strong>. Double confirmation is required before
                  placement.
                </span>
              </div>
            )}

            {cart.budget_warning && !cart.high_value_order && (
              <div className="flex items-start gap-2 rounded-xl border border-warn/25 bg-warn-soft px-3 py-2 text-xs text-warn">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{cart.budget_warning}</span>
              </div>
            )}

            {cart.city_warning && (
              <div className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warn-soft px-3 py-2 text-xs text-warn">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{cart.city_warning}</span>
              </div>
            )}

            <div className="divide-y divide-border-subtle">
              {cart.items.map((item) => (
                <div key={item.dish_id} className="py-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-start gap-2">
                      <div className="mt-1">
                        <VegDot vegType={item.veg_type} />
                      </div>
                      <div>
                        <p className="text-sm font-medium text-ink">{item.name}</p>
                        <p className="text-[11px] text-ink-muted">
                          <span className="font-mono">{item.dish_id}</span> · ₹{item.price} each
                        </p>
                      </div>
                    </div>
                    <span className="text-sm font-semibold text-ink">₹{item.line_total}</span>
                  </div>

                  <div className="mt-2 flex items-center justify-between">
                    <div className="inline-flex items-center rounded-lg border border-border-subtle bg-canvas">
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Decrease quantity of ${item.name}`}
                        onClick={() =>
                          void runAction(() => api.updateCartItem(item.dish_id, item.quantity - 1))
                        }
                        className="px-2 py-1 text-ink-muted hover:text-ink disabled:opacity-50"
                      >
                        <Minus className="h-3.5 w-3.5" />
                      </button>
                      <span className="min-w-[24px] text-center text-xs font-semibold text-ink">
                        {item.quantity}
                      </span>
                      <button
                        type="button"
                        disabled={busy || item.quantity >= 50}
                        aria-label={`Increase quantity of ${item.name}`}
                        onClick={() =>
                          void runAction(() => api.updateCartItem(item.dish_id, item.quantity + 1))
                        }
                        className="px-2 py-1 text-ink-muted hover:text-ink disabled:opacity-50"
                      >
                        <Plus className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`Remove ${item.name}`}
                      onClick={() => void runAction(() => api.removeCartItem(item.dish_id))}
                      className="text-ink-muted hover:text-danger disabled:opacity-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            {preview && (
              <div className="rounded-xl border border-spice/30 bg-spice-soft p-3 text-xs">
                <p className="font-semibold text-ink">Order preview ready</p>
                <p className="mt-1 text-ink-muted">
                  Deliver to: <span className="text-ink">{preview.delivery_address.address_text}</span>
                </p>
                <p className="mt-0.5 text-ink-muted">
                  ETA: <span className="text-ink">{preview.eta_minutes} min</span> · Total:{" "}
                  <span className="font-semibold text-ink">₹{preview.total_inr}</span>
                </p>
                {preview.city_warning && (
                  <p className="mt-2 rounded-lg bg-warn-soft px-2 py-1 font-medium text-warn">
                    {preview.city_warning}
                  </p>
                )}
                {preview.requires_high_value_ack && hvAcknowledged && (
                  <p className="mt-2 rounded-lg bg-warn-soft px-2 py-1 font-medium text-warn">
                    Final confirmation: click below to confirm placing ₹{preview.total_inr}.
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {cart && cart.items.length > 0 && (
        <div className="border-t border-border-subtle bg-canvas px-5 py-4">
          <div className="mb-3 space-y-1 text-xs">
            <div className="flex justify-between text-ink-muted">
              <span>Subtotal</span>
              <span>₹{cart.subtotal_inr}</span>
            </div>
            <div className="flex justify-between text-ink-muted">
              <span>Delivery & tax</span>
              <span>₹{cart.delivery_fee_inr + cart.tax_inr}</span>
            </div>
            <div className="flex justify-between border-t border-border-subtle pt-1.5 text-sm font-bold text-ink">
              <span>Total</span>
              <span>₹{cart.total_inr}</span>
            </div>
          </div>

          {!preview ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handlePreview()}
              className="w-full rounded-xl bg-spice px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-spice-dark disabled:opacity-50"
            >
              {busy ? "Preparing preview…" : "Preview order"}
            </button>
          ) : (
            <div className="space-y-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handlePlace()}
                className="w-full rounded-xl bg-safe px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:opacity-90 disabled:opacity-50"
              >
                {busy
                  ? "Placing order…"
                  : preview.requires_high_value_ack && !hvAcknowledged
                    ? `I acknowledge ₹${preview.total_inr} (>₹2,000)`
                    : `Confirm & place ₹${preview.total_inr}`}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setPreview(null);
                  setHvAcknowledged(false);
                }}
                className="w-full rounded-xl border border-border-subtle bg-surface px-4 py-2 text-xs font-medium text-ink-muted hover:text-ink disabled:opacity-50"
              >
                Cancel preview
              </button>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
