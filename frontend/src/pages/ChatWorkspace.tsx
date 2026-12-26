import { useCallback, useEffect, useRef, useState } from "react";
import { Menu, ShoppingBag, X } from "lucide-react";
import { CartDrawer } from "../components/CartDrawer";
import { ChatPane } from "../components/ChatPane";
import { Sidebar } from "../components/Sidebar";
import { api } from "../lib/api";
import { streamSse } from "../lib/sse";
import type {
  Cart,
  ChatMessage,
  ConversationSummary,
  Order,
  PastOrderUsual,
  PendingSwitch,
  PreviewOrder,
  ToolTraceEntry,
} from "../types/api";

const CART_MUTATING_TOOL_NAMES = new Set([
  "add_to_cart",
  "update_cart_item",
  "remove_from_cart",
  "clear_cart",
]);

export function ChatWorkspace() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [usuals, setUsuals] = useState<PastOrderUsual[]>([]);
  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);

  const [streamingText, setStreamingText] = useState("");
  const [streamingTools, setStreamingTools] = useState<ToolTraceEntry[]>([]);
  const [sending, setSending] = useState(false);
  const [pendingHighValue, setPendingHighValue] = useState(false);
  const [hasPendingConfirmation, setHasPendingConfirmation] = useState(false);
  const [pendingSwitch, setPendingSwitch] = useState<PendingSwitch | null>(null);
  const [voiceEnabled, setVoiceEnabled] = useState(false);
  const [voiceMaxSeconds, setVoiceMaxSeconds] = useState(30);
  const [error, setError] = useState<string | null>(null);
  const [errorRetryable, setErrorRetryable] = useState(false);

  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);
  const chatAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      chatAbortRef.current?.abort();
    };
  }, []);

  const loadSidebarData = useCallback(async () => {
    try {
      const [convList, cartRes, prefRes] = await Promise.all([
        api.listConversations(),
        api.getCart(),
        api.preferences(),
      ]);
      setConversations(convList);
      setCart(cartRes);
      setUsuals(prefRes.usuals);
    } catch {
      // handled silently on initial boot
    }
  }, []);

  useEffect(() => {
    void loadSidebarData();
    void api
      .voiceStatus()
      .then((vs) => {
        setVoiceEnabled(vs.stt_enabled);
        setVoiceMaxSeconds(vs.max_seconds);
      })
      .catch(() => setVoiceEnabled(false));
  }, [loadSidebarData]);

  const refreshCart = useCallback(async () => {
    try {
      setCart(await api.getCart());
    } catch {
      // keep existing cart view
    }
  }, []);

  const handleSelectConversation = async (id: string): Promise<void> => {
    chatAbortRef.current?.abort();
    setSending(false);
    setStreamingText("");
    setStreamingTools([]);
    setError(null);
    setErrorRetryable(false);
    setMobileNavOpen(false);
    try {
      const detail = await api.getConversation(id);
      setActiveConvId(detail.conversation.id);
      setMessages(detail.messages);
      setHasPendingConfirmation(detail.conversation.has_pending_confirmation);
      setPendingHighValue(detail.conversation.pending_requires_high_value);
      setPendingSwitch(detail.conversation.pending_switch ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load conversation.");
      setErrorRetryable(false);
    }
  };

  const handleNewChat = (): void => {
    chatAbortRef.current?.abort();
    setSending(false);
    setActiveConvId(null);
    setMessages([]);
    setStreamingText("");
    setStreamingTools([]);
    setHasPendingConfirmation(false);
    setPendingHighValue(false);
    setPendingSwitch(null);
    setError(null);
    setErrorRetryable(false);
    setMobileNavOpen(false);
  };

  const handleCartChange = (next: Cart): void => {
    setCart(next);
    if (next.items.length === 0) {
      setHasPendingConfirmation(false);
      setPendingHighValue(false);
      setPendingSwitch(null);
    } else if (pendingSwitch && next.version !== pendingSwitch.cart_version) {
      setPendingSwitch(null);
    }
  };

  const handleKeepCart = async (): Promise<void> => {
    if (!activeConvId) {
      setPendingSwitch(null);
      return;
    }
    const keptName = pendingSwitch?.current_restaurant_name || "current";
    try {
      const updated = await api.dismissPendingSwitch(activeConvId);
      setPendingSwitch(null);
      setConversations((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      setMessages((prev) => [
        ...prev,
        {
          id: `keep-${Date.now()}`,
          turn_number: prev.length + 1,
          role: "assistant",
          content: `Kept your **${keptName}** cart unchanged.`,
          tool_trace: [],
          created_at: new Date().toISOString(),
        },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not dismiss switch prompt.");
      setErrorRetryable(false);
    }
  };

  const handleSend = async (text: string): Promise<void> => {
    setSending(true);
    setError(null);
    setErrorRetryable(false);
    setStreamingText("");
    setStreamingTools([]);

    const tempUserMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      turn_number: messages.length + 1,
      role: "user",
      content: text,
      tool_trace: [],
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, tempUserMsg]);

    let nextConvId = activeConvId;
    let assembledText = "";
    const traceMap = new Map<string, ToolTraceEntry>();
    let latestPreview: PreviewOrder | null = null;
    let latestOrderId: string | null = null;

    const syncTools = (): void => setStreamingTools(Array.from(traceMap.values()));

    const controller = new AbortController();
    chatAbortRef.current?.abort();
    chatAbortRef.current = controller;

    try {
      await streamSse(
        "/api/chat",
        {
          method: "POST",
          signal: controller.signal,
          body: JSON.stringify({
            message: text,
            conversation_id: activeConvId,
          }),
        },
        (ev) => {
          if (ev.event === "conversation") {
            nextConvId = String(ev.data.conversation_id ?? nextConvId ?? "");
            if (nextConvId) setActiveConvId(nextConvId);
          } else if (ev.event === "text_delta") {
            assembledText += String(ev.data.delta ?? "");
            setStreamingText(assembledText);
          } else if (ev.event === "tool_call") {
            const callId = String(ev.data.call_id);
            traceMap.set(callId, {
              call_id: callId,
              name: String(ev.data.name),
              arguments: (ev.data.arguments as Record<string, unknown>) ?? {},
              status: "running",
            });
            syncTools();
          } else if (ev.event === "tool_result") {
            const callId = String(ev.data.call_id);
            traceMap.set(callId, {
              call_id: callId,
              name: String(ev.data.name),
              arguments: (ev.data.arguments as Record<string, unknown>) ?? {},
              status: "ok",
              result: (ev.data.result as Record<string, unknown>) ?? {},
              latency_ms: Number(ev.data.latency_ms ?? 0),
            });
            syncTools();
          } else if (ev.event === "guardrail_blocked") {
            const callId = String(ev.data.call_id);
            traceMap.set(callId, {
              call_id: callId,
              name: String(ev.data.name),
              arguments: (ev.data.arguments as Record<string, unknown>) ?? {},
              status: "blocked",
              error_code: String(ev.data.error_code ?? "BLOCKED"),
              error_message: String(ev.data.error_message ?? ""),
              latency_ms: Number(ev.data.latency_ms ?? 0),
            });
            syncTools();
          } else if (ev.event === "cart_updated") {
            void refreshCart();
            // Any cart mutation (incl. clear_cart) invalidates any prior preview or switch.
            setHasPendingConfirmation(false);
            setPendingHighValue(false);
            setPendingSwitch(null);
          } else if (ev.event === "restaurant_switch_required") {
            setHasPendingConfirmation(false);
            setPendingHighValue(false);
            setPendingSwitch(ev.data as unknown as PendingSwitch);
          } else if (ev.event === "confirmation_required") {
            latestPreview = ev.data as unknown as PreviewOrder;
            setHasPendingConfirmation(true);
            setPendingHighValue(Boolean(ev.data.requires_high_value_ack));
            setPendingSwitch(null);
          } else if (ev.event === "order_placed") {
            const placed = ev.data as unknown as Order;
            latestOrderId = placed.order_id;
            setActiveOrderId(placed.order_id);
            setHasPendingConfirmation(false);
            setPendingHighValue(false);
            setPendingSwitch(null);
            void refreshCart();
            void api.preferences().then((p) => setUsuals(p.usuals));
          } else if (ev.event === "error") {
            setError(String(ev.data.message ?? "Genie could not complete this turn."));
            setErrorRetryable(Boolean(ev.data.retryable));
            const touchedCart = Array.from(traceMap.values()).some(
              (t) => t.status === "ok" && CART_MUTATING_TOOL_NAMES.has(t.name)
            );
            if (touchedCart) {
              void refreshCart();
            }
          }
        }
      );

      const finalTools = Array.from(traceMap.values());
      if (assembledText || finalTools.length > 0 || latestPreview || latestOrderId) {
        setMessages((prev) => [
          ...prev,
          {
            id: `asst-${Date.now()}`,
            turn_number: prev.length + 1,
            role: "assistant",
            content: assembledText,
            tool_trace: finalTools,
            created_at: new Date().toISOString(),
            preview: latestPreview,
            live_order_id: latestOrderId,
          },
        ]);
      }

      if (nextConvId) {
        const updatedConvs = await api.listConversations();
        setConversations(updatedConvs);
        const match = updatedConvs.find((c) => c.id === nextConvId);
        if (match) {
          setHasPendingConfirmation(match.has_pending_confirmation);
          setPendingHighValue(match.pending_requires_high_value);
          setPendingSwitch(match.pending_switch ?? null);
        }
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err instanceof Error ? err.message : "Could not send message.");
      setErrorRetryable(false);
    } finally {
      if (chatAbortRef.current === controller) {
        chatAbortRef.current = null;
        setSending(false);
        setStreamingText("");
        setStreamingTools([]);
      }
    }
  };

  const handleReorderUsual = (usual: PastOrderUsual): void => {
    const list = usual.items.map((i) => `${i.quantity}x ${i.name} (${i.dish_id})`).join(", ");
    void handleSend(`Reorder my usual from ${usual.restaurant_name} (${usual.restaurant_id}): ${list}`);
  };

  const handleOrderPlacedDirect = (order: Order): void => {
    setActiveOrderId(order.order_id);
    setHasPendingConfirmation(false);
    setPendingHighValue(false);
    setPendingSwitch(null);
    void refreshCart();
    void api.preferences().then((p) => setUsuals(p.usuals));
    setMessages((prev) => [
      ...prev,
      {
        id: `direct-order-${Date.now()}`,
        turn_number: prev.length + 1,
        role: "assistant",
        content: `Order **${order.order_id}** placed at **${order.restaurant_name}** for **₹${order.total_inr}**. Live updates are streaming below.`,
        tool_trace: [],
        created_at: new Date().toISOString(),
        live_order_id: order.order_id,
      },
    ]);
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-canvas">
      {/* Mobile top bar */}
      <div className="flex items-center justify-between border-b border-border-subtle bg-surface px-4 py-2.5 lg:hidden">
        <button
          type="button"
          onClick={() => setMobileNavOpen(true)}
          aria-label="Open menu"
          className="rounded-lg p-1.5 text-ink hover:bg-surface-muted"
        >
          <Menu className="h-5 w-5" />
        </button>
        <span className="font-display text-base font-bold text-ink">Twiggy Genie</span>
        <button
          type="button"
          onClick={() => setMobileCartOpen(true)}
          aria-label="Open cart"
          className="relative rounded-lg p-1.5 text-ink hover:bg-surface-muted"
        >
          <ShoppingBag className="h-5 w-5" />
          {cart && cart.item_count > 0 && (
            <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-spice px-1 text-[10px] font-bold text-white">
              {cart.item_count}
            </span>
          )}
        </button>
      </div>

      <div className="grid flex-1 overflow-hidden lg:grid-cols-[270px_1fr_340px]">
        <div className="hidden overflow-hidden lg:block">
          <Sidebar
            conversations={conversations}
            activeConversationId={activeConvId}
            usuals={usuals}
            onSelectConversation={(id) => void handleSelectConversation(id)}
            onNewChat={handleNewChat}
            onReorderUsual={handleReorderUsual}
          />
        </div>

        <div className="overflow-hidden">
          <ChatPane
            messages={messages}
            streamingText={streamingText}
            streamingTools={streamingTools}
            sending={sending}
            cartHasItems={Boolean(cart && cart.items.length > 0)}
            pendingHighValue={pendingHighValue}
            hasPendingConfirmation={hasPendingConfirmation}
            pendingSwitch={pendingSwitch}
            voiceEnabled={voiceEnabled}
            voiceMaxSeconds={voiceMaxSeconds}
            error={error}
            errorRetryable={errorRetryable}
            onSend={(text) => void handleSend(text)}
            onKeepCart={() => void handleKeepCart()}
          />
        </div>

        <div className="hidden overflow-hidden lg:block">
          <CartDrawer
            cart={cart}
            activeOrderId={activeOrderId}
            onCartChange={handleCartChange}
            onOrderPlaced={handleOrderPlacedDirect}
            onClearActiveOrder={() => setActiveOrderId(null)}
          />
        </div>
      </div>

      {/* Mobile drawers */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="w-72 max-w-[85vw] bg-surface shadow-xl">
            <div className="flex justify-end px-2 pt-2">
              <button
                type="button"
                onClick={() => setMobileNavOpen(false)}
                className="rounded-lg p-1 text-ink-muted"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="h-[calc(100%-36px)]">
              <Sidebar
                conversations={conversations}
                activeConversationId={activeConvId}
                usuals={usuals}
                onSelectConversation={(id) => void handleSelectConversation(id)}
                onNewChat={handleNewChat}
                onReorderUsual={handleReorderUsual}
              />
            </div>
          </div>
          <div
            className="flex-1 bg-black/30"
            onClick={() => setMobileNavOpen(false)}
            role="presentation"
          />
        </div>
      )}

      {mobileCartOpen && (
        <div className="fixed inset-0 z-50 flex justify-end lg:hidden">
          <div
            className="flex-1 bg-black/30"
            onClick={() => setMobileCartOpen(false)}
            role="presentation"
          />
          <div className="w-80 max-w-[90vw] bg-surface shadow-xl">
            <div className="flex justify-end px-2 pt-2">
              <button
                type="button"
                onClick={() => setMobileCartOpen(false)}
                className="rounded-lg p-1 text-ink-muted"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="h-[calc(100%-36px)]">
              <CartDrawer
                cart={cart}
                activeOrderId={activeOrderId}
                onCartChange={handleCartChange}
                onOrderPlaced={handleOrderPlacedDirect}
                onClearActiveOrder={() => setActiveOrderId(null)}
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
