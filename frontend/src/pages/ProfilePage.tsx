import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowLeft, CheckCircle2, Plus, ShieldCheck, X } from "lucide-react";
import { Sidebar } from "../components/Sidebar";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { CANONICAL_ALLERGENS, SUPPORTED_CITIES, type Diet } from "../types/api";

export function ProfilePage() {
  const { profile, setProfileData } = useAuth();
  const [city, setCity] = useState(profile?.city ?? "Bengaluru");
  const [addressText, setAddressText] = useState(profile?.address_text ?? "");
  const [diet, setDiet] = useState<Diet>(profile?.diet ?? "veg");
  const [allergens, setAllergens] = useState<string[]>(profile?.allergens ?? []);
  const [customAllergen, setCustomAllergen] = useState("");
  const [budget, setBudget] = useState(String(profile?.default_budget_inr ?? 500));
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (name: string): void => {
    setSaved(false);
    setAllergens((prev) =>
      prev.includes(name) ? prev.filter((a) => a !== name) : [...prev, name]
    );
  };

  const addCustomAllergen = (): void => {
    const cleaned = customAllergen.trim().toLowerCase();
    if (!cleaned) return;
    setSaved(false);
    if (!allergens.includes(cleaned)) setAllergens((prev) => [...prev, cleaned]);
    setCustomAllergen("");
  };

  const handleSave = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const updated = await api.updateProfile({
        city,
        address_text: addressText.trim(),
        diet,
        allergens,
        default_budget_inr: Math.max(1, Number(budget) || 500),
      });
      setProfileData(updated);
      setAllergens(updated.allergens);
      setAddressText(updated.address_text);
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update profile.");
    } finally {
      setSaving(false);
    }
  };

  const untracked = allergens.filter(
    (a) => !CANONICAL_ALLERGENS.includes(a as (typeof CANONICAL_ALLERGENS)[number])
  );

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
        <div className="mx-auto max-w-2xl">
          <Link
            to="/"
            className="mb-2 inline-flex items-center gap-1 text-xs font-semibold text-spice hover:underline lg:hidden"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Genie
          </Link>
          <h1 className="font-display text-2xl font-bold text-ink">Profile & safety rules</h1>
          <p className="mt-1 text-sm text-ink-muted">
            Changing your diet, allergens, or address immediately takes effect inside server-side
            order guardrails and invalidates any stale order previews.
          </p>

          <form
            onSubmit={(e) => void handleSave(e)}
            className="mt-6 space-y-5 rounded-3xl border border-border-subtle bg-surface p-6 shadow-sm sm:p-8"
          >
            {error && (
              <div className="rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs font-medium text-danger">
                {error}
              </div>
            )}
            {saved && (
              <div className="flex items-center gap-2 rounded-xl border border-safe/25 bg-safe-soft px-3.5 py-2.5 text-xs font-semibold text-safe">
                <CheckCircle2 className="h-4 w-4" />
                <span>Profile updated. Guardrails now enforce your latest rules.</span>
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="pr-city">
                  City
                </label>
                <select
                  id="pr-city"
                  value={city}
                  onChange={(e) => {
                    setCity(e.target.value);
                    setSaved(false);
                  }}
                  className="w-full rounded-xl border border-border-subtle bg-canvas px-3 py-2.5 text-sm focus:border-spice focus:outline-none"
                >
                  {SUPPORTED_CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="pr-budget">
                  Default budget (₹)
                </label>
                <input
                  id="pr-budget"
                  type="number"
                  min={1}
                  max={100000}
                  value={budget}
                  onChange={(e) => {
                    setBudget(e.target.value);
                    setSaved(false);
                  }}
                  className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2.5 text-sm focus:border-spice focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-ink" htmlFor="pr-address">
                Delivery address
              </label>
              <input
                id="pr-address"
                type="text"
                required
                value={addressText}
                onChange={(e) => {
                  setAddressText(e.target.value);
                  setSaved(false);
                }}
                className="w-full rounded-xl border border-border-subtle bg-canvas px-3.5 py-2.5 text-sm focus:border-spice focus:outline-none"
              />
            </div>

            <div>
              <span className="mb-1.5 block text-xs font-semibold text-ink">Diet preference</span>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {(["veg", "jain", "eggetarian", "nonveg"] as Diet[]).map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => {
                      setDiet(d);
                      setSaved(false);
                    }}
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

              <div className="mt-2.5 flex gap-2">
                <input
                  type="text"
                  value={customAllergen}
                  onChange={(e) => setCustomAllergen(e.target.value)}
                  placeholder="Add custom allergen (e.g. sesame)"
                  className="flex-1 rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-xs focus:border-spice focus:outline-none"
                />
                <button
                  type="button"
                  onClick={addCustomAllergen}
                  className="inline-flex items-center gap-1 rounded-xl border border-border-subtle bg-canvas px-3 py-2 text-xs font-semibold text-ink hover:bg-surface-muted"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add
                </button>
              </div>

              {untracked.length > 0 && (
                <div className="mt-3 space-y-2 rounded-xl border border-warn/25 bg-warn-soft p-3 text-xs text-warn">
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <p>
                      The v1 dataset tracks only the 7 canonical allergens above. Custom entries (
                      <strong>{untracked.join(", ")}</strong>) are saved, but dish metadata does not
                      yet tag them.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {untracked.map((a) => (
                      <span
                        key={a}
                        className="inline-flex items-center gap-1 rounded-full border border-warn/30 bg-surface px-2 py-0.5 text-[11px]"
                      >
                        {a}
                        <button type="button" onClick={() => toggleAllergen(a)}>
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-between border-t border-border-subtle pt-4">
              <span className="flex items-center gap-1.5 text-xs text-safe">
                <ShieldCheck className="h-4 w-4" />
                Enforced on REST & /mcp
              </span>
              <button
                type="submit"
                disabled={saving}
                className="rounded-xl bg-spice px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-spice-dark disabled:opacity-50"
              >
                {saving ? "Saving…" : "Save changes"}
              </button>
            </div>
          </form>
        </div>
      </main>
    </div>
  );
}
