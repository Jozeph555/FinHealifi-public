import { useCallback, useEffect, useState } from "react";
import api from "../services/api";
import StatusStrip from "../components/home/StatusStrip";
import OnboardingProgress from "../components/home/OnboardingProgress";
import ActionCards from "../components/home/ActionCards";
import AdvisorThread from "../components/home/AdvisorThread";
import { advisorPlanNote } from "../utils/advisor";

// Головний екран: стан боргів, знайомство, наступні дії, питання й радник.
export default function Home() {
  const [data, setData] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [busyKey, setBusyKey] = useState(null);
  const [stepError, setStepError] = useState(null);

  const load = useCallback(async () => {
    setIsLoading(true);
    setLoadError(false);
    try {
      const res = await api.get("/home");
      setData(res.data);
    } catch {
      setLoadError(true);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function handleSecondary(action) {
    setBusyKey(action.key);
    setStepError(null);
    try {
      await api.post(`/steps/${action.key}`, { status: action.secondary.status });
      const res = await api.get("/home");
      setData(res.data);
    } catch {
      setStepError("Не вдалося зберегти. Спробуй ще раз.");
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="font-display text-2xl font-semibold text-forest">Головна</h1>

      {isLoading && !data ? (
        <p className="text-sm text-ink/50">Завантаження...</p>
      ) : loadError && !data ? (
        <div className="rounded-xl border border-ink/10 bg-white p-4">
          <p className="text-sm text-ink">Не вдалося завантажити головну.</p>
          <button
            type="button"
            onClick={load}
            className="mt-2 rounded-lg bg-forest px-4 py-2 text-sm font-medium text-paper transition hover:bg-forest-light"
          >
            Спробувати ще раз
          </button>
        </div>
      ) : (
        <>
          <StatusStrip summary={data.summary} />
          <OnboardingProgress onboarding={data.onboarding} />
          {stepError && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{stepError}</p>}
          <ActionCards actions={data.actions} onSecondary={handleSecondary} busyKey={busyKey} />
          <AdvisorThread quickQuestions={data.quick_questions} planNote={advisorPlanNote(data)} />
        </>
      )}
    </div>
  );
}
