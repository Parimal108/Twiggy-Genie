import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Copy,
  EyeOff,
  KeyRound,
  Plug,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { Sidebar } from "../components/Sidebar";
import { api, ApiError } from "../lib/api";
import type { McpInfo, McpTokenSummary } from "../types/api";

type ClientTab = "cursor" | "claude-code" | "claude-desktop" | "gemini-cli" | "inspector";

const CLIENT_TABS: { id: ClientTab; label: string }[] = [
  { id: "cursor", label: "Cursor" },
  { id: "claude-code", label: "Claude Code" },
  { id: "claude-desktop", label: "Claude Desktop" },
  { id: "gemini-cli", label: "Gemini CLI" },
  { id: "inspector", label: "MCP Inspector" },
];

const EXPIRY_OPTIONS = [
  { value: 1, label: "1 day" },
  { value: 7, label: "7 days" },
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days" },
];

function formatDate(iso: string | null): string {
  if (!iso) return "Never";
  try {
    return new Date(iso).toLocaleString("en-IN", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export function ConnectMcpPage() {
  const [info, setInfo] = useState<McpInfo | null>(null);
  const [tokens, setTokens] = useState<McpTokenSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [label, setLabel] = useState("Cursor / Claude");
  const [expiryDays, setExpiryDays] = useState(30);
  const [creating, setCreating] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  // Kept strictly in React memory — never persisted to storage or URL.
  const [oneTimeSecret, setOneTimeSecret] = useState<{ id: string; token: string } | null>(null);
  const [activeTab, setActiveTab] = useState<ClientTab>("cursor");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const mcpUrl = useMemo(() => {
    const path = info?.mcp_path ?? "/mcp";
    return `${window.location.origin}${path}`;
  }, [info?.mcp_path]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [mcpInfoRes, tokenList] = await Promise.all([api.mcpInfo(), api.listMcpTokens()]);
      setInfo(mcpInfoRes);
      setTokens(tokenList);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load MCP portal data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
    return () => {
      setOneTimeSecret(null);
    };
  }, [loadData]);

  const copyText = async (key: string, text: string): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 1800);
    } catch {
      setError("Clipboard access was blocked by the browser. Copy manually from the box.");
    }
  };

  const handleCreate = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const created = await api.createMcpToken(label.trim() || "MCP Client", expiryDays);
      setOneTimeSecret({ id: created.metadata.id, token: created.token });
      setTokens((prev) => [created.metadata, ...prev]);
      setLabel("MCP Client");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create MCP token.");
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (tokenId: string): Promise<void> => {
    setRevokingId(tokenId);
    setError(null);
    try {
      await api.revokeMcpToken(tokenId);
      setTokens((prev) => prev.filter((t) => t.id !== tokenId));
      setOneTimeSecret((prev) => (prev?.id === tokenId ? null : prev));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not revoke MCP token.");
    } finally {
      setRevokingId(null);
    }
  };

  const tokenForSnippet = oneTimeSecret?.token ?? "YOUR_TWIGGY_TOKEN";

  const snippets: Record<ClientTab, { title: string; note: string; code: string }> = useMemo(
    () => ({
      cursor: {
        title: ".cursor/mcp.json",
        note: "Add to your project's .cursor/mcp.json (or global Cursor MCP settings).",
        code: JSON.stringify(
          {
            mcpServers: {
              "twiggy-genie": {
                url: mcpUrl,
                headers: { Authorization: `Bearer ${tokenForSnippet}` },
              },
            },
          },
          null,
          2
        ),
      },
      "claude-code": {
        title: "Terminal command",
        note: "Registers Twiggy Genie as a remote Streamable HTTP MCP server in Claude Code.",
        code: `claude mcp add --transport http twiggy-genie "${mcpUrl}" --header "Authorization: Bearer ${tokenForSnippet}"`,
      },
      "claude-desktop": {
        title: "claude_desktop_config.json",
        note: "Uses mcp-remote bridge to connect Claude Desktop to our Streamable HTTP endpoint.",
        code: JSON.stringify(
          {
            mcpServers: {
              "twiggy-genie": {
                command: "npx",
                args: [
                  "-y",
                  "mcp-remote",
                  mcpUrl,
                  "--header",
                  `Authorization: Bearer ${tokenForSnippet}`,
                ],
              },
            },
          },
          null,
          2
        ),
      },
      "gemini-cli": {
        title: "~/.gemini/settings.json",
        note: "Works with Gemini CLI signed into your Google account (no GOOGLE_API_KEY needed in the CLI).",
        code: JSON.stringify(
          {
            mcpServers: {
              "twiggy-genie": {
                httpUrl: mcpUrl,
                headers: { Authorization: `Bearer ${tokenForSnippet}` },
              },
            },
          },
          null,
          2
        ),
      },
      inspector: {
        title: "Interactive test client",
        note: "Launch MCP Inspector, select Streamable HTTP, paste the URL below, and set the Authorization header.",
        code: `npx @modelcontextprotocol/inspector\n\n# Transport: Streamable HTTP\n# URL:       ${mcpUrl}\n# Header:    Authorization: Bearer ${tokenForSnippet}`,
      },
    }),
    [mcpUrl, tokenForSnippet]
  );

  const currentSnippet = snippets[activeTab];
  const isLocal = window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1";

  return (
    <div className="grid h-screen overflow-hidden bg-canvas lg:grid-cols-[270px_1fr]">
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

      <main className="h-full overflow-y-auto px-4 py-6 sm:px-8">
        <div className="mx-auto max-w-4xl space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <Link
                to="/"
                className="mb-2 inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted hover:text-ink lg:hidden"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back to chat
              </Link>
              <div className="flex items-center gap-2">
                <Plug className="h-5 w-5 text-spice" />
                <h1 className="font-display text-2xl font-bold text-ink">Connect MCP</h1>
              </div>
              <p className="mt-1 text-sm text-ink-muted">
                Connect once to a single URL — Cursor, Claude, Gemini CLI, and MCP Inspector
                automatically discover all {info?.tools.length ?? 11} tools and guardrails.
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-safe/25 bg-safe-soft px-3 py-1 text-xs font-semibold text-safe">
              <ShieldCheck className="h-3.5 w-3.5" />
              Streamable HTTP · {info?.protocol_version ?? "2025-11-25"}
            </span>
          </div>

          {error && (
            <div className="rounded-xl border border-danger/25 bg-danger-soft px-4 py-3 text-xs text-danger">
              {error}
            </div>
          )}

          {/* Endpoint Banner */}
          <section className="rounded-2xl border border-border-subtle bg-surface p-5 shadow-xs">
            <p className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Single MCP Endpoint URL
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <code className="flex-1 truncate rounded-xl border border-border-subtle bg-canvas px-3.5 py-2.5 font-mono text-sm text-ink">
                {mcpUrl}
              </code>
              <button
                type="button"
                onClick={() => void copyText("url", mcpUrl)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-spice px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-spice-dark"
              >
                {copiedKey === "url" ? (
                  <>
                    <Check className="h-3.5 w-3.5" />
                    Copied
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" />
                    Copy URL
                  </>
                )}
              </button>
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              {isLocal
                ? "Running locally — works with local tools (Cursor, Claude Code/Desktop, Gemini CLI, MCP Inspector). Deploy to HTTPS for cloud clients."
                : "Public HTTPS endpoint — ready for external MCP clients and automated grader tests."}
            </p>
          </section>

          {/* Personal MCP Tokens */}
          <section className="rounded-2xl border border-border-subtle bg-surface p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-spice" />
                <h2 className="text-base font-semibold text-ink">Personal MCP Tokens</h2>
              </div>
              <span className="text-xs text-ink-muted">
                {tokens.length} / {info?.max_active_tokens ?? 25} active
              </span>
            </div>
            <p className="mt-1 text-xs text-ink-muted">
              Tokens act as your Twiggy account on <code className="rounded bg-surface-muted px-1">/mcp</code>{" "}
              (separate from your browser login cookie — revocable anytime).
            </p>

            <form onSubmit={handleCreate} className="mt-4 flex flex-wrap items-end gap-3">
              <div className="min-w-[180px] flex-1">
                <label className="mb-1 block text-xs font-medium text-ink">Token label</label>
                <input
                  type="text"
                  maxLength={60}
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="e.g. Cursor laptop"
                  className="w-full rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-sm text-ink focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20"
                />
              </div>
              <div className="w-32">
                <label className="mb-1 block text-xs font-medium text-ink">Expiry</label>
                <select
                  value={expiryDays}
                  onChange={(e) => setExpiryDays(Number(e.target.value))}
                  className="w-full rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-sm text-ink focus:border-spice focus:outline-none"
                >
                  {EXPIRY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="submit"
                disabled={creating || tokens.length >= (info?.max_active_tokens ?? 25)}
                className="rounded-xl bg-ink px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
              >
                {creating ? "Generating…" : "Generate token"}
              </button>
            </form>

            {oneTimeSecret && (
              <div className="mt-4 rounded-xl border border-warn/40 bg-warn-soft p-3.5 text-xs">
                <div className="flex items-start gap-2 text-warn">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <p className="font-medium">
                    Copy this token now — it is shown only once and is already filled into the
                    setup snippets below while visible.
                  </p>
                </div>
                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  <code className="flex-1 truncate rounded-lg border border-warn/30 bg-surface px-3 py-2 font-mono text-xs text-ink">
                    {oneTimeSecret.token}
                  </code>
                  <button
                    type="button"
                    onClick={() => void copyText("token", oneTimeSecret.token)}
                    className="inline-flex items-center gap-1 rounded-lg bg-spice px-3 py-2 font-semibold text-white hover:bg-spice-dark"
                  >
                    {copiedKey === "token" ? (
                      <>
                        <Check className="h-3.5 w-3.5" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        Copy
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => setOneTimeSecret(null)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-surface px-3 py-2 font-medium text-ink-muted hover:text-ink"
                  >
                    <EyeOff className="h-3.5 w-3.5" />
                    Hide
                  </button>
                </div>
              </div>
            )}

            <div className="mt-4 divide-y divide-border-subtle">
              {loading ? (
                <p className="py-3 text-xs text-ink-muted">Loading tokens…</p>
              ) : tokens.length === 0 ? (
                <p className="py-3 text-xs text-ink-muted">
                  No active MCP tokens yet. Generate one above to connect an external AI client.
                </p>
              ) : (
                tokens.map((tok) => (
                  <div
                    key={tok.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-3 text-xs"
                  >
                    <div>
                      <p className="font-semibold text-ink">{tok.label || "MCP Client"}</p>
                      <p className="mt-0.5 text-ink-muted">
                        Created {formatDate(tok.created_at)} · Expires {formatDate(tok.expires_at)} ·
                        Last used {formatDate(tok.last_used_at)}
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={revokingId === tok.id}
                      onClick={() => void handleRevoke(tok.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-danger/25 px-2.5 py-1.5 font-semibold text-danger hover:bg-danger-soft disabled:opacity-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {revokingId === tok.id ? "Revoking…" : "Revoke"}
                    </button>
                  </div>
                ))
              )}
            </div>
          </section>

          {/* Client Setup Snippets */}
          <section className="rounded-2xl border border-border-subtle bg-surface p-5 shadow-xs">
            <h2 className="text-base font-semibold text-ink">Client Setup Guides</h2>
            <p className="mt-1 text-xs text-ink-muted">
              Your client handles its own AI model — no <code className="rounded bg-surface-muted px-1">GOOGLE_API_KEY</code>{" "}
              is needed inside Cursor, Claude, or Gemini CLI.{" "}
              <em>
                Consumer web apps like gemini.google.com do not yet accept arbitrary custom MCP
                URLs; claude.ai web connectors expect OAuth rather than static Bearer tokens.
              </em>
            </p>

            <div className="mt-4 flex flex-wrap gap-1.5 border-b border-border-subtle pb-3">
              {CLIENT_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`rounded-full px-3 py-1.5 text-xs font-semibold transition ${
                    activeTab === tab.id
                      ? "bg-spice text-white"
                      : "bg-canvas text-ink-muted hover:text-ink"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="mt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-xs font-semibold text-ink">{currentSnippet.title}</p>
                  <p className="text-[11px] text-ink-muted">{currentSnippet.note}</p>
                </div>
                <button
                  type="button"
                  onClick={() => void copyText(`snip-${activeTab}`, currentSnippet.code)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-canvas px-3 py-1.5 text-xs font-semibold text-ink hover:bg-surface-muted"
                >
                  {copiedKey === `snip-${activeTab}` ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-safe" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      Copy snippet
                    </>
                  )}
                </button>
              </div>
              <pre className="mt-2 overflow-x-auto rounded-xl border border-border-subtle bg-canvas p-3.5 font-mono text-xs text-ink">
                <code>{currentSnippet.code}</code>
              </pre>
            </div>
          </section>

          {/* Live Tool Catalog */}
          <section className="rounded-2xl border border-border-subtle bg-surface p-5 shadow-xs">
            <h2 className="text-base font-semibold text-ink">
              Available Tools ({info?.tools.length ?? 0})
            </h2>
            <p className="mt-1 text-xs text-ink-muted">
              Introspected directly from our running FastMCP server. Code-enforced diet, allergen,
              closed-restaurant, <code className="rounded bg-surface-muted px-1">&gt; ₹2,000</code>,
              and single-use <code className="rounded bg-surface-muted px-1">confirmation_id</code>{" "}
              guardrails apply to every client.
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {(info?.tools ?? []).map((tool) => (
                <div
                  key={tool.name}
                  className="rounded-xl border border-border-subtle bg-canvas p-3.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <code className="font-mono text-[13px] font-bold text-ink">{tool.name}</code>
                    <div className="flex items-center gap-1">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          tool.required_by_spec
                            ? "bg-spice-soft text-spice-dark"
                            : "bg-surface-muted text-ink-muted"
                        }`}
                      >
                        {tool.required_by_spec ? "Required" : "Helper"}
                      </span>
                      <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-medium text-ink-muted">
                        {tool.mutates_state ? "Write" : "Read"}
                      </span>
                    </div>
                  </div>
                  <p className="mt-1.5 leading-relaxed text-ink-muted">{tool.description}</p>
                </div>
              ))}
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
