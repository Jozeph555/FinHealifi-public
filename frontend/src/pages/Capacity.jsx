import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import api from "../services/api";
import AffordabilityPanel from "../components/AffordabilityPanel";
import useAffordability from "../hooks/useAffordability";
import useStepCompletion from "../hooks/useStepCompletion";
import { parseExtraInput } from "../utils/affordability";
import { capacityView, initialCapacityExtra, planReturnUrl } from "../utils/capacity";

// «Спроможність»: історія вільного потоку для суми, яку вводить користувач.
// Поле перевірки власне: воно нічого не змінює в плані.
export default function Capacity() {
  const [searchParams] = useSearchParams();
  const extraParam = searchParams.get("extra");
  const navigate = useNavigate();
  const { skip } = useStepCompletion();
  const [input, setInput] = useState(() => initialCapacityExtra(extraParam, null));
  const touched = useRef(false);
  const parsed = parseExtraInput(input);
  const { data, error, isLoading } = useAffordability(parsed.value);
  const view = capacityView({ data, error });

  // Без ?extra — додатковий платіж чинного плану, доки поле не змінили.
  useEffect(() => {
    if (extraParam !== null) return;
    api
      .get("/debt/plan/active")
      .then((res) => {
        const kop = res.data.effective?.extra_monthly_kop ?? res.data.extra_monthly_kop;
        if (!touched.current && Number.isFinite(kop)) setInput(initialCapacityExtra(null, kop / 100));
      })
      .catch(() => {});
  }, [extraParam]);

  // Крок «спроможність» переглянуто.
  useEffect(() => {
    skip("capacity", "seen").catch(() => {});
  }, [skip]);

  return (
    <div className="space-y-6">
      <h1 className="font-display text-2xl font-semibold text-forest">Спроможність</h1>

      {view === "empty" ? (
        <section className="rounded-xl border border-ink/10 bg-white p-5 text-sm text-ink">
          <p>
            Для цього потрібно щонайменше 3 повні місяці свіжих транзакцій.
            {data?.data_stale ? " Останні транзакції давно не оновлювалися." : ""}
          </p>
          <Link to="/onboarding" className="mt-2 inline-block font-medium text-forest underline decoration-forest/30 underline-offset-2">
            Додати транзакції →
          </Link>
        </section>
      ) : (
        <section className="space-y-4 rounded-xl border border-ink/10 bg-white p-5">
          {data?.facts_sentence && <p className="text-ink">{data.facts_sentence}</p>}
          <div>
            <label htmlFor="capacity-extra" className="block text-sm font-medium text-ink">
              Що буде, якщо платити X грн на місяць понад обов'язкові
            </label>
            <p className="mb-1 text-xs text-ink/50">Це лише перевірка: план від цього не змінюється.</p>
            <input
              id="capacity-extra"
              type="text"
              inputMode="decimal"
              value={input}
              onChange={(e) => {
                touched.current = true;
                setInput(e.target.value);
              }}
              aria-invalid={parsed.error ? "true" : "false"}
              className="w-48 rounded-lg border border-ink/15 bg-white px-3 py-2 font-mono outline-none focus:border-forest focus:ring-1 focus:ring-forest"
            />
            {parsed.error && <p className="mt-1 text-xs text-brick">{parsed.error}</p>}
          </div>
          {view === "error" ? (
            <p className="text-sm text-brick">{error}</p>
          ) : view === "loading" ? (
            <p className="text-xs text-ink/50">{isLoading || parsed.value !== null ? "Завантаження..." : ""}</p>
          ) : (
            <AffordabilityPanel data={data} extraValue={parsed.value ?? data.extra_uah} />
          )}
        </section>
      )}

      <button
        type="button"
        onClick={() => navigate(planReturnUrl(extraParam))}
        className="rounded-lg bg-forest px-4 py-2 text-sm font-medium text-paper transition hover:bg-forest-light"
      >
        Перейти до плану →
      </button>
    </div>
  );
}
