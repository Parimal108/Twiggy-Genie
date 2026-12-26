import { Link, useLocation } from "react-router-dom";
import {
  AlertTriangle,
  History,
  LogOut,
  MapPin,
  MessageSquare,
  Plug,
  Plus,
  RotateCcw,
  Sparkles,
  User,
} from "lucide-react";
import { useAuth } from "../lib/auth";
import type { ConversationSummary, PastOrderUsual } from "../types/api";
import { DietBadge } from "./Badges";

interface SidebarProps {
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  usuals: PastOrderUsual[];
  onSelectConversation: (id: string) => void;
  onNewChat: () => void;
  onReorderUsual: (usual: PastOrderUsual) => void;
}

export function Sidebar({
  conversations,
  activeConversationId,
  usuals,
  onSelectConversation,
  onNewChat,
  onReorderUsual,
}: SidebarProps) {
  const { profile, logout } = useAuth();
  const location = useLocation();

  const navClass = (path: string): string =>
    `flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition ${
      location.pathname === path
        ? "bg-spice-soft text-spice-dark"
        : "text-ink-muted hover:bg-surface-muted hover:text-ink"
    }`;

  return (
    <aside className="flex h-full flex-col border-r border-border-subtle bg-surface">
      <div className="border-b border-border-subtle px-5 py-4">
        <Link to="/" className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-spice text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <p className="font-display text-lg font-bold leading-none text-ink">Twiggy Genie</p>
            <p className="mt-0.5 text-[11px] text-ink-muted">Safe MCP food ordering</p>
          </div>
        </Link>
      </div>

      {profile && (
        <div className="border-b border-border-subtle px-5 py-3.5">
          <div className="flex items-center justify-between gap-2">
            <DietBadge diet={profile.diet} />
            <span className="text-xs font-medium text-ink-muted">
              ₹{profile.default_budget_inr} budget
            </span>
          </div>
          <p className="mt-2 flex items-center gap-1.5 text-xs text-ink-muted">
            <MapPin className="h-3.5 w-3.5 shrink-0 text-spice" />
            <span className="truncate">{profile.city}</span>
          </p>
          {profile.allergens.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1">
              {profile.allergens.map((a) => (
                <span
                  key={a}
                  className="rounded-full border border-danger/20 bg-danger-soft px-2 py-0.5 text-[10px] font-medium text-danger"
                >
                  no {a.replace("_", " ")}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      <nav className="space-y-1 px-3 py-3">
        <Link to="/" className={navClass("/")}>
          <MessageSquare className="h-4 w-4" />
          <span>Genie chat</span>
        </Link>
        <Link to="/orders" className={navClass("/orders")}>
          <History className="h-4 w-4" />
          <span>Orders</span>
        </Link>
        <Link to="/profile" className={navClass("/profile")}>
          <User className="h-4 w-4" />
          <span>Profile & safety</span>
        </Link>
        <Link to="/connect-mcp" className={navClass("/connect-mcp")}>
          <Plug className="h-4 w-4" />
          <span>Connect MCP</span>
        </Link>
      </nav>

      <div className="flex-1 overflow-y-auto px-3 pb-3">
        {location.pathname === "/" && (
          <>
            <div className="mt-2 flex items-center justify-between px-2">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                Chats
              </span>
              <button
                type="button"
                onClick={onNewChat}
                className="inline-flex items-center gap-1 rounded-lg px-1.5 py-1 text-[11px] font-semibold text-spice hover:bg-spice-soft"
              >
                <Plus className="h-3 w-3" />
                New
              </button>
            </div>
            <div className="mt-1 space-y-0.5">
              {conversations.length === 0 ? (
                <p className="px-2 py-2 text-xs text-ink-muted">No conversations yet.</p>
              ) : (
                conversations.map((conv) => (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => onSelectConversation(conv.id)}
                    className={`w-full truncate rounded-lg px-2.5 py-2 text-left text-xs transition ${
                      activeConversationId === conv.id
                        ? "bg-surface-muted font-semibold text-ink"
                        : "text-ink-muted hover:bg-canvas hover:text-ink"
                    }`}
                  >
                    {conv.title}
                  </button>
                ))
              )}
            </div>

            {usuals.length > 0 && (
              <div className="mt-5">
                <p className="px-2 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                  Your usual
                </p>
                <div className="mt-1.5 space-y-2">
                  {usuals.map((u) => (
                    <div
                      key={`${u.restaurant_id}-${u.items.map((i) => i.dish_id).join(",")}`}
                      className="rounded-xl border border-border-subtle bg-canvas p-2.5 text-xs"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="font-semibold text-ink">{u.restaurant_name}</p>
                        <span className="shrink-0 font-semibold text-ink-muted">
                          ₹{u.estimated_total_inr}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-ink-muted">
                        {u.items.map((i) => `${i.quantity}× ${i.name}`).join(", ")}
                      </p>
                      {u.reorder_safe ? (
                        <button
                          type="button"
                          onClick={() => onReorderUsual(u)}
                          className="mt-2 inline-flex items-center gap-1 rounded-lg bg-safe-soft px-2 py-1 text-[11px] font-semibold text-safe hover:opacity-90"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Reorder safely
                        </button>
                      ) : (
                        <p className="mt-2 flex items-center gap-1 text-[10.5px] font-medium text-danger">
                          <AlertTriangle className="h-3 w-3 shrink-0" />
                          Unsafe for updated profile
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>

      <div className="border-t border-border-subtle px-3 py-3">
        <button
          type="button"
          onClick={() => void logout()}
          className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium text-ink-muted hover:bg-danger-soft hover:text-danger"
        >
          <LogOut className="h-4 w-4" />
          <span>Sign out</span>
        </button>
      </div>
    </aside>
  );
}
