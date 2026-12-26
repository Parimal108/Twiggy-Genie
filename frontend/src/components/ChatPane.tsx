import { useEffect, useRef, useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  Loader2,
  Mic,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { useVoiceRecorder } from "../hooks/useVoiceRecorder";
import type {
  ChatMessage,
  Order,
  PendingSwitch,
  PreviewOrder,
  ToolTraceEntry,
  VoiceLanguage,
} from "../types/api";
import { OrderTimeline } from "./OrderTimeline";
import { ToolTraceCard } from "./ToolTraceCard";

interface ChatPaneProps {
  messages: ChatMessage[];
  streamingText: string;
  streamingTools: ToolTraceEntry[];
  sending: boolean;
  cartHasItems: boolean;
  pendingHighValue: boolean;
  hasPendingConfirmation: boolean;
  pendingSwitch: PendingSwitch | null;
  voiceEnabled?: boolean;
  voiceMaxSeconds?: number;
  error: string | null;
  errorRetryable?: boolean;
  onSend: (text: string) => void;
  onKeepCart: () => void;
  onOrderUpdate?: (order: Order) => void;
}

const MAX_INPUT_CHARS = 2000;

function stripMarkdownForSpeech(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[*_~#>|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function formatTimer(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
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

function SwitchCartCard({
  pendingSwitch,
  onReplace,
  onKeep,
}: {
  pendingSwitch: PendingSwitch;
  onReplace: () => void;
  onKeep: () => void;
}) {
  const newLineTotal = pendingSwitch.requested_unit_price_inr * pendingSwitch.requested_quantity;
  return (
    <div className="mb-2.5 rounded-xl border border-warn/30 bg-warn-soft/70 p-3 text-xs">
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-ink">Replace your current cart?</p>
          <p className="mt-0.5 text-ink-muted">
            Current cart: <span className="font-medium text-ink">{pendingSwitch.current_restaurant_name}</span>{" "}
            (<span className="font-mono">{pendingSwitch.current_restaurant_id}</span>) ·{" "}
            {pendingSwitch.current_item_count} item(s) · ₹{pendingSwitch.current_total_inr}
          </p>
          <p className="mt-0.5 text-ink-muted">
            New item: <span className="font-medium text-ink">{pendingSwitch.requested_quantity}× {pendingSwitch.requested_dish_name}</span>{" "}
            from <span className="font-medium text-ink">{pendingSwitch.requested_restaurant_name}</span>{" "}
            (<span className="font-mono">{pendingSwitch.requested_restaurant_id}</span>) · ₹{newLineTotal}
          </p>
        </div>
      </div>
      <div className="mt-2.5 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={onReplace}
          className="rounded-full bg-spice px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-spice-dark"
        >
          Replace cart with {pendingSwitch.requested_restaurant_name}
        </button>
        <button
          type="button"
          onClick={onKeep}
          className="rounded-full border border-border-subtle bg-surface px-3.5 py-1.5 text-xs font-semibold text-ink hover:bg-surface-muted"
        >
          Keep {pendingSwitch.current_restaurant_name} cart
        </button>
      </div>
    </div>
  );
}

export function ChatPane({
  messages,
  streamingText,
  streamingTools,
  sending,
  cartHasItems,
  pendingHighValue,
  hasPendingConfirmation,
  pendingSwitch,
  voiceEnabled = false,
  voiceMaxSeconds = 30,
  error,
  errorRetryable,
  onSend,
  onKeepCart,
  onOrderUpdate,
}: ChatPaneProps) {
  const [input, setInput] = useState("");
  const [voiceLang, setVoiceLang] = useState<VoiceLanguage>("auto");
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const ttsSupported =
    typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined";

  const voice = useVoiceRecorder({
    maxSeconds: voiceMaxSeconds,
    language: voiceLang,
    onTranscript: (text) => {
      setInput((prev) => {
        const merged = prev.trim() ? `${prev.trim()} ${text}` : text;
        return merged.slice(0, MAX_INPUT_CHARS);
      });
      window.setTimeout(() => inputRef.current?.focus(), 0);
    },
  });

  useEffect(() => {
    return () => {
      if (ttsSupported) {
        window.speechSynthesis.cancel();
      }
    };
  }, [ttsSupported]);

  const toggleSpeak = (msgId: string, content: string): void => {
    if (!ttsSupported) return;
    if (speakingMsgId === msgId) {
      window.speechSynthesis.cancel();
      setSpeakingMsgId(null);
      return;
    }
    window.speechSynthesis.cancel();
    const clean = stripMarkdownForSpeech(content);
    if (!clean) return;
    const utterance = new SpeechSynthesisUtterance(clean);
    const voices = window.speechSynthesis.getVoices();
    const indianVoice = voices.find(
      (v) => v.lang.toLowerCase() === "en-in" || v.lang.toLowerCase() === "hi-in"
    );
    if (indianVoice) utterance.voice = indianVoice;
    utterance.onend = () => setSpeakingMsgId(null);
    utterance.onerror = () => setSpeakingMsgId(null);
    setSpeakingMsgId(msgId);
    window.speechSynthesis.speak(utterance);
  };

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
                  <>
                    <div className="max-w-none overflow-x-auto space-y-1.5 [&_code]:rounded [&_code]:bg-surface-muted [&_code]:px-1 [&_code]:text-xs [&_ol]:list-decimal [&_ol]:space-y-1 [&_ol]:pl-5 [&_table]:w-full [&_table]:border-collapse [&_table]:text-xs [&_td]:border [&_td]:border-border-subtle [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:border-border-subtle [&_th]:bg-surface-muted [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_th]:font-semibold [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:pl-5">
                      {/* No rehype-raw + strict http/https urlTransform prevents XSS */}
                      <ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={safeUrlTransform}>
                        {msg.content}
                      </ReactMarkdown>
                    </div>
                    {ttsSupported && msg.content.trim().length > 0 && (
                      <div className="mt-2 flex justify-end">
                        <button
                          type="button"
                          onClick={() => toggleSpeak(msg.id, msg.content)}
                          aria-label={
                            speakingMsgId === msg.id ? "Stop reading reply" : "Read reply aloud"
                          }
                          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium text-ink-muted transition hover:bg-surface-muted hover:text-ink"
                        >
                          {speakingMsgId === msg.id ? (
                            <>
                              <VolumeX className="h-3 w-3 text-spice" />
                              Stop
                            </>
                          ) : (
                            <>
                              <Volume2 className="h-3 w-3" />
                              Listen
                            </>
                          )}
                        </button>
                      </div>
                    )}
                  </>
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
              <p>{error}</p>
              {errorRetryable && (
                <p className="mt-1 text-[11px] opacity-85">
                  You can retry in a few moments — any completed tool actions are shown above.
                </p>
              )}
            </div>
          )}

          <div ref={endRef} />
        </div>
      </div>

      <div className="border-t border-border-subtle bg-surface px-4 py-3 sm:px-6">
        <div className="mx-auto max-w-2xl">
          {pendingSwitch && cartHasItems && !sending && (
            <SwitchCartCard
              pendingSwitch={pendingSwitch}
              onReplace={() => onSend("yes, replace my cart")}
              onKeep={onKeepCart}
            />
          )}

          {hasPendingConfirmation && cartHasItems && !sending && !pendingSwitch && (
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

          {voice.error && (
            <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-danger/25 bg-danger-soft px-3 py-2 text-xs text-danger">
              <span>{voice.error}</span>
              <button
                type="button"
                onClick={voice.reset}
                aria-label="Dismiss voice error"
                className="shrink-0 rounded p-0.5 hover:bg-danger/10"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {voice.state === "recording" && (
            <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-spice/30 bg-spice-soft px-3 py-2 text-xs">
              <span className="flex items-center gap-2 font-medium text-ink">
                <span className="h-2 w-2 animate-pulse rounded-full bg-danger" />
                Listening… {formatTimer(voice.elapsedSeconds)} / {formatTimer(voice.maxSeconds)}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={voice.stop}
                  className="inline-flex items-center gap-1 rounded-full bg-spice px-3 py-1 font-semibold text-white hover:bg-spice-dark"
                >
                  <Square className="h-3 w-3 fill-current" />
                  Stop
                </button>
                <button
                  type="button"
                  onClick={voice.cancel}
                  className="rounded-full border border-border-subtle bg-surface px-2.5 py-1 font-medium text-ink-muted hover:text-ink"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {voice.state === "transcribing" && (
            <div className="mb-2 flex items-center gap-2 rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-xs text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-spice" />
              Transcribing with Whisper…
            </div>
          )}

          <form onSubmit={handleSubmit} className="flex items-center gap-2">
            <input
              ref={inputRef}
              type="text"
              value={input}
              maxLength={MAX_INPUT_CHARS}
              disabled={sending || voice.state === "recording" || voice.state === "transcribing"}
              onChange={(e) => setInput(e.target.value)}
              placeholder='Ask e.g. "spicy veg under ₹300 in 30 min" or tap mic'
              className="flex-1 rounded-xl border border-border-subtle bg-canvas px-4 py-2.5 text-sm text-ink placeholder:text-ink-muted focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20 disabled:opacity-60"
            />
            {voiceEnabled && voice.supported && (
              <div className="flex items-center gap-1">
                <select
                  aria-label="Voice language"
                  value={voiceLang}
                  disabled={sending || voice.state !== "idle" && voice.state !== "error"}
                  onChange={(e) => setVoiceLang(e.target.value as VoiceLanguage)}
                  className="hidden h-[42px] rounded-xl border border-border-subtle bg-canvas px-2 text-xs font-medium text-ink-muted focus:border-spice focus:outline-none sm:block"
                >
                  <option value="auto">Auto</option>
                  <option value="hi">HI</option>
                  <option value="en">EN</option>
                </select>
                <button
                  type="button"
                  disabled={sending || voice.state === "transcribing"}
                  onClick={() => {
                    if (voice.state === "recording") {
                      voice.stop();
                    } else {
                      void voice.start();
                    }
                  }}
                  aria-label={voice.state === "recording" ? "Stop recording" : "Speak order"}
                  title={
                    voice.state === "recording"
                      ? "Stop & transcribe"
                      : "Speak in English or Hinglish"
                  }
                  className={`inline-flex h-[42px] w-[42px] items-center justify-center rounded-xl border transition disabled:opacity-50 ${
                    voice.state === "recording"
                      ? "border-danger bg-danger text-white"
                      : "border-border-subtle bg-canvas text-ink-muted hover:border-spice/40 hover:text-spice"
                  }`}
                >
                  {voice.state === "transcribing" ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : voice.state === "recording" ? (
                    <Square className="h-3.5 w-3.5 fill-current" />
                  ) : (
                    <Mic className="h-4 w-4" />
                  )}
                </button>
              </div>
            )}
            <button
              type="submit"
              disabled={sending || voice.state === "recording" || voice.state === "transcribing" || !input.trim()}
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
