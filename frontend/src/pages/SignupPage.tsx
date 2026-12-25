import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Plus, Sparkles, X } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { CANONICAL_ALLERGENS, SUPPORTED_CITIES, type Diet } from "../types/api";

export function SignupPage() {
  const { setSessionData } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [city, setCity] = useState<string>("Bengaluru");
  const [addressText, setAddressText] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [customAllergen, setCustomAllergen] = useState("");
  const [budget, setBudget] = useState("500");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (name: string): void => {
    setAllergens((prev) =>
      prev.includes(name) ? prev.filter((a) => a !== name) : [...prev, name]
    );
  };

  const addCustomAllergen = (): void => {
    const cleaned = customAllergen.trim().toLowerCase();
    if (!cleaned) return;
    if (!allergens.includes(cleaned)) setAllergens((prev) => [...prev, cleaned]);
    setCustomAllergen("");
  };

  const handleSubmit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const session = await api.signup({
        email,
        password,
        city,
        address_text: addressText.trim() || undefined,
        diet,
        allergens,
        default_budget_inr: Math.max(1, Number(budget) || 500),
      });
      setSessionData(session.user, session.profile);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create account.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-canvas px-4 py-10">
      <div className="w-full max-w-lg rounded-3xl border border-border-subtle bg-surface p-8 shadow-sm">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-spice text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h1 className="font-display text-2xl font-bold text-ink">Create your Genie profile</h1>
            <p className="text-xs text-ink-muted">
              Your diet & allergens are enforced deterministically on every order.
            </p>
          </div>
        </div>

        {error && (
          <div className="mt-4 rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs font-medium text-danger">
            {error}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="su-email">
                Email
              </label>
              <input
                id="su-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2 text-sm focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="su-pw">
                Password (8+ chars)
              </label>
              <input
                id="su-pw"
                type="password"
                minLength={8}
                maxLength={128}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2 text-sm focus:border-spice focus:outline-none focus:ring-2 focus:ring-spice/20"
              />
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="su-city">
                City
              </label>
              <select
                id="su-city"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-sm focus:border-spice focus:outline-none"
              >
                {SUPPORTED_CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="su-budget">
                Default budget (₹)
              </label>
              <input
                id="su-budget"
                type="number"
                min={1}
                max={100000}
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2 text-sm focus:border-spice focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="su-address">
              Delivery address (optional)
            </label>
            <input
              id="su-address"
              type="text"
              value={addressText}
              onChange={(e) => setAddressText(e.target.value)}
              placeholder={`Defaults to City Center, ${city}`}
              className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2 text-sm focus:border-spice focus:outline-none"
            />
          </div>

          <div>
            <span className="mb-1.5 block text-xs font-semibold text-ink">Diet preference</span>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {(["veg", "jain", "eggetarian", "nonveg"] as Diet[]).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDiet(d)}
                  className={`rounded-xl border px-3 py-2 text-xs font-semibold capitalize transition ${
                    diet === d
                      ? "border-spice bg-spice-soft text-spice-dark"
                      : "border-border-subtle bg-canvas text-ink-muted hover:text-ink"
                  }`}
                >
                  {d === "nonveg" ? "Non-Veg" : d}
                </button>
              ))}
            </div>
          </div>

          <div>
            <span className="mb-1.5 block text-xs font-semibold text-ink">Allergens to block</span>
            <div className="flex flex-wrap gap-1.5">
              {CANONICAL_ALLERGENS.map((a) => {
                const active = allergens.includes(a);
                return (
                  <button
                    key={a}
                    type="button"
                    onClick={() => toggleAllergen(a)}
                    className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                      active
                        ? "border-danger bg-danger-soft text-danger"
                        : "border-border-subtle bg-canvas text-ink-muted hover:text-ink"
                    }`}
                  >
                    {a.replace("_", " ")}
                  </button>
                );
              })}
            </div>
            <div className="mt-2 flex gap-2">
              <input
                type="text"
                value={customAllergen}
                onChange={(e) => setCustomAllergen(e.target.value)}
                placeholder="Add custom allergen (e.g. sesame)"
                className="flex-1 rounded-xl border border-border-subtle bg-canvas px-3 py-1.5 text-xs focus:border-spice focus:outline-none"
              />
              <button
                type="button"
                onClick={addCustomAllergen}
                className="inline-flex items-center gap-1 rounded-xl border border-border-subtle bg-canvas px-3 py-1.5 text-xs font-semibold text-ink hover:bg-surface-muted"
              >
                <Plus className="h-3.5 w-3.5" />
                Add
              </button>
            </div>
            {allergens.some((a) => !CANONICAL_ALLERGENS.includes(a as (typeof CANONICAL_ALLERGENS)[number])) && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {allergens
                  .filter((a) => !CANONICAL_ALLERGENS.includes(a as (typeof CANONICAL_ALLERGENS)[number]))
                  .map((a) => (
                    <span
                      key={a}
                      className="inline-flex items-center gap-1 rounded-full bg-warn-soft px-2.5 py-0.5 text-[11px] font-medium text-warn"
                    >
                      {a}
                      <button type="button" onClick={() => toggleAllergen(a)}>
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
              </div>
            )}
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-spice px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-spice-dark disabled:opacity-50"
          >
            {submitting ? "Creating account…" : "Create account & start ordering"}
          </button>
        </form>

        <p className="mt-5 text-center text-xs text-ink-muted">
          Already have an account?{" "}
          <Link to="/login" className="font-semibold text-spice hover:underline">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
