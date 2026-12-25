import { useEffect, useRef, useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import { AlertTriangle, Send, ShieldCheck, Sparkles } from "lucide-react";
import type { ChatMessage, Order, PreviewOrder, ToolTraceEntry } from "../types/api";
import { OrderTimeline } from "./OrderTimeline";
import { ToolTraceCard } from "./ToolTraceCard";

interface ChatPaneProps {
  messages: ChatMessage[];
  streamingText: string;
  streamingTools: ToolTraceEntry[];
  sending: boolean;
  pendingHighValue: boolean;
  hasPendingConfirmation: boolean;
  error: string | null;
  onSend: (text: string) => void;
  onOrderUpdate?: (order: Order) => void;
}

const STARTER_PROMPTS = [
  "Order something spicy under ₹300 that arrives in 30 minutes",
  "Suggest a light lunch matching my profile",
  "Thoda teekha veg dinner under ₹350",
  "Something nice",
];

function safeUrlTransform(url: string): string {
  try {
    const parsed = new URL(url, window.location.origin);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch {
    // drop invalid URLs
  }
  return "";
}

function PreviewCard({ preview }: { preview: PreviewOrder }) {
  return (
    <div className="mt-2 rounded-xl border border-spice/30 bg-spice-soft/70 p-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <p className="font-semibold text-ink">Order preview · {preview.restaurant_name}</p>
        <span className="font-bold text-ink">₹{preview.total_inr}</span>
      </div>
      <p className="mt-1 text-ink-muted">
        Address: <span className="text-ink">{preview.delivery_address.address_text}</span> · ETA{" "}
        <span className="text-ink">{preview.eta_minutes} min</span>
      </p>
      <ul className="mt-2 space-y-0.5 text-ink-muted">
        {preview.items.map((it) => (
          <li key={it.dish_id} className="flex justify-between">
            <span>
              {it.quantity}× {it.name} <code className="text-[10px]">({it.dish_id})</code>
            </span>
            <span>₹{it.line_total}</span>
          </li>
        ))}
      </ul>
      {preview.requires_high_value_ack && (
        <div className="mt-2 flex items-center gap-1.5 rounded-lg bg-warn-soft px-2 py-1 font-medium text-warn">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          <span>Exceeds ₹2,000 — requires two separate confirmations.</span>
        </div>
      )}
    </div>
  );
}

export function ChatPane({
  messages,
  streamingText,
  streamingTools,
  sending,
  pendingHighValue,
  hasPendingConfirmation,
  error,
  onSend,
  onOrderUpdate,
}: ChatPaneProps) {
  const [input, setInput] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streamingText, streamingTools.length]);

  const handleSubmit = (e: FormEvent): void => {
    e.preventDefault();
    const text = input.trim();
    if (!text || sending) return;
    setInput("");
    onSend(text);
  };

  return (
    <section className="flex h-full flex-col bg-canvas">
      <div className="flex items-center justify-between border-b border-border-subtle bg-surface/80 px-6 py-3.5 backdrop-blur">
        <div>
          <h1 className="font-display text-lg font-bold text-ink">Order with Genie</h1>
          <p className="text-xs text-ink-muted">
            Powered by the same remote <code className="rounded bg-surface-muted px-1">/mcp</code>{" "}
            tools & code-enforced guardrails
          </p>
        </div>
        <span className="hidden items-center gap-1.5 rounded-full border border-safe/25 bg-safe-soft px-3 py-1 text-xs font-semibold text-safe sm:inline-flex">
          <ShieldCheck className="h-3.5 w-3.5" />
          Guardrails active
        </span>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
        <div className="mx-auto max-w-2xl space-y-5">
          {messages.length === 0 && !sending && (
            <div className="py-10 text-center">
              <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-spice-soft text-spice">
                <Sparkles className="h-7 w-7" />
              </div>
              <h2 className="mt-4 font-display text-2xl font-bold text-ink">
                What are you craving today?
              </h2>
              <p className="mx-auto mt-2 max-w-md text-sm text-ink-muted">
                I check your diet, allergens, restaurant status, and ETA in server code—and never
                place an order without your confirmation.
              </p>
              <div className="mt-6 grid gap-2 sm:grid-cols-2">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => onSend(prompt)}
                    className="rounded-xl border border-border-subtle bg-surface px-4 py-3 text-left text-xs font-medium text-ink shadow-xs transition hover:border-spice/40 hover:bg-spice-soft/50"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  msg.role === "user"
                    ? "bg-ink text-white"
                    : "border border-border-subtle bg-surface text-ink shadow-xs"
                }`}
              >
                {msg.role === "assistant" ? (
                  <div className="prose prose-sm max-w-none space-y-1.5 [&_code]:rounded [&_code]:bg-surface-muted [&_code]:px-1 [&_code]:text-xs [&_li]:ml-4 [&_ul]:list-disc">
                    {/* No rehype-raw + strict http/https urlTransform prevents XSS */}
                    <ReactMarkdown urlTransform={safeUrlTransform}>{msg.content}</ReactMarkdown>
                  </div>
                ) : (
                  <p className="whitespace-pre-wrap">{msg.content}</p>
                )}

                {msg.role === "assistant" && msg.tool_trace.length > 0 && (
                  <ToolTraceCard entries={msg.tool_trace} />
                )}
                {msg.preview && <PreviewCard preview={msg.preview} />}
                {msg.live_order_id && (
                  <div className="mt-3">
                    <OrderTimeline
                      orderId={msg.live_order_id}
                      compact
                      onOrderUpdate={onOrderUpdate}
                    />
                  </div>
                )}
              </div>
            </div>
          ))}

          {sending && (
            <div className="flex justify-start">
              <div className="w-full max-w-[88%] rounded-2xl border border-border-subtle bg-surface px-4 py-3 text-sm text-ink shadow-xs">
                {streamingText ? (
                  <div className="space-y-1.5 whitespace-pre-wrap">
                    {streamingText}
                    <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-spice align-middle" />
                  </div>
                ) : (
                  <span className="flex items-center gap-2 text-xs text-ink-muted">
                    <Sparkles className="h-3.5 w-3.5 animate-pulse text-spice" />
                    Thinking & calling Twiggy MCP tools…
                  </span>
                )}
                {streamingTools.length > 0 && <ToolTraceCard entries={streamingTools} />}
              </div>
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-danger/25 bg-danger-soft px-4 py-3 text-xs text-danger">
              {error}
            </div>
          )}

          <div ref={endRef} />
        </div>
      </div>

      <div className="border-t border-border-subtle bg-surface px-4 py-3 sm:px-6">
        <div className="mx-auto max-w-2xl">
          {hasPendingConfirmation && !sending && (
            <div className="mb-2 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => onSend(pendingHighValue ? "yes, confirm" : "yes, place order")}
                className="rounded-full bg-safe px-3.5 py-1.5 text-xs font-semibold text-white transition hover:opacity-90"
              >
                {pendingHighValue ? "Yes, confirm >₹2,000 order" : "Yes, place order"}
              </button>
              <button
                type="button"
                onClick={() => onSend("cancel, don't place the order")}
                className="rounded-full border border-border-subtle bg-canvas px-3.5 py-1.5 text-xs font-semibold text-ink-muted hover:text-danger"
              >
                Cancel
              </button>
            </div>
          )}

          <form onSubmit={handleSubmit} className="flex items-center gap-2">
            <input
              type="text"
              value={input}
              maxLength={2000}
              disabled={sending}
              onChange={(e) => setInput(e.target.value)}
              placeholder='Ask e.g. "spicy veg under ₹300 in 30 min" or "make it two"'
              className="flex-1 rounded-xl border border-border-subtle bg-canvas px-4 py-2.5 text-sm text-ink placeholder:text-ink-muted focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20 disabled:opacity-60"
            />
            <button
              type="submit"
              disabled={sending || !input.trim()}
              aria-label="Send message"
              className="inline-flex h-[42px] items-center justify-center gap-1.5 rounded-xl bg-spice px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-spice-dark disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
              <span className="hidden sm:inline">Send</span>
            </button>
          </form>
        </div>
      </div>
    </section>
  );
}
