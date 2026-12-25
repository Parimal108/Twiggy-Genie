import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, Package } from "lucide-react";
import { OrderTimeline } from "../components/OrderTimeline";
import { Sidebar } from "../components/Sidebar";
import { api } from "../lib/api";
import type { Order } from "../types/api";

export function OrdersPage() {
  const [orders, setOrders] = useState<Order[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api
      .listOrders()
      .then(setOrders)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load orders."))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="grid h-screen bg-canvas lg:grid-cols-[270px_1fr]">
      <div className="hidden overflow-hidden lg:block">
        <Sidebar
          conversations={[]}
          activeConversationId={null}
          usuals={[]}
          onSelectConversation={() => {}}
          onNewChat={() => {}}
          onReorderUsual={() => {}}
        />
      </div>

      <main className="overflow-y-auto px-5 py-8 sm:px-8">
        <div className="mx-auto max-w-3xl">
          <div className="flex items-center justify-between gap-4">
            <div>
              <Link
                to="/"
                className="mb-2 inline-flex items-center gap-1 text-xs font-semibold text-spice hover:underline lg:hidden"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back to Genie
              </Link>
              <h1 className="font-display text-2xl font-bold text-ink">Your orders</h1>
              <p className="text-sm text-ink-muted">
                Active orders stream live status updates via SSE.
              </p>
            </div>
          </div>

          {error && (
            <div className="mt-5 rounded-xl border border-danger/25 bg-danger-soft px-4 py-3 text-xs text-danger">
              {error}
            </div>
          )}

          {loading ? (
            <p className="mt-8 text-sm text-ink-muted">Loading orders…</p>
          ) : orders.length === 0 ? (
            <div className="mt-12 rounded-3xl border border-border-subtle bg-surface p-10 text-center">
              <Package className="mx-auto h-8 w-8 text-ink-muted" />
              <p className="mt-3 text-sm font-semibold text-ink">No orders yet</p>
              <p className="mt-1 text-xs text-ink-muted">
                Start a chat with Genie to place your first order.
              </p>
              <Link
                to="/"
                className="mt-5 inline-flex rounded-xl bg-spice px-4 py-2 text-xs font-semibold text-white hover:bg-spice-dark"
              >
                Go to Genie chat
              </Link>
            </div>
          ) : (
            <div className="mt-6 space-y-4">
              {orders.map((order) => (
                <OrderTimeline key={order.order_id} orderId={order.order_id} initialOrder={order} />
              ))}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
