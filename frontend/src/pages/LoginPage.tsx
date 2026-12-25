import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ShieldCheck, Sparkles } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

export function LoginPage() {
  const { setSessionData } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const session = await api.login({ email, password });
      setSessionData(session.user, session.profile);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-canvas px-4 py-10">
      <div className="w-full max-w-md rounded-3xl border border-border-subtle bg-surface p-8 shadow-sm">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-spice text-white shadow-sm">
            <Sparkles className="h-6 w-6" />
          </div>
          <div>
            <h1 className="font-display text-2xl font-bold text-ink">Twiggy Genie</h1>
            <p className="text-xs text-ink-muted">Safe AI food ordering across 6 cities</p>
          </div>
        </div>

        <h2 className="mt-7 text-lg font-semibold text-ink">Welcome back</h2>
        <p className="mt-1 text-sm text-ink-muted">
          Sign in to access your diet profile, live cart, and order history.
        </p>

        {error && (
          <div className="mt-4 rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs font-medium text-danger">
            {error}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="login-email">
              Email
            </label>
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2.5 text-sm text-ink focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="login-password">
              Password
            </label>
            <input
              id="login-password"
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2.5 text-sm text-ink focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-spice px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-spice-dark disabled:opacity-50"
          >
            {submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>

        <div className="mt-5 flex items-center gap-2 rounded-xl bg-safe-soft px-3 py-2 text-[11px] text-safe">
          <ShieldCheck className="h-4 w-4 shrink-0" />
          <span>HttpOnly cookie session · allergens & diet enforced in server code.</span>
        </div>

        <p className="mt-6 text-center text-xs text-ink-muted">
          New to Twiggy Genie?{" "}
          <Link to="/signup" className="font-semibold text-spice hover:underline">
            Create an account
          </Link>
        </p>
      </div>
    </div>
  );
}
