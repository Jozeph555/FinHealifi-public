import { progressPercent, stepStatusView } from "../../utils/home";

// «Знайомство: N з M кроків» зі смугою; розгортається у список кроків. Без onboarding не рендериться.
export default function OnboardingProgress({ onboarding }) {
  if (!onboarding) return null;
  const pct = progressPercent(onboarding);
  return (
    <details className="rounded-xl border border-ink/10 bg-white p-4">
      <summary className="cursor-pointer list-none">
        <div className="flex items-center justify-between gap-3 text-sm">
          <span className="font-medium text-ink">
            Знайомство: {onboarding.done} з {onboarding.total} кроків
          </span>
          <span className="text-xs text-ink/50">Показати кроки ▾</span>
        </div>
        <div
          className="mt-2 h-2 rounded bg-ink/5"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={onboarding.total}
          aria-valuenow={onboarding.done}
        >
          <div className="h-2 rounded bg-sage/70" style={{ width: `${pct}%` }} />
        </div>
      </summary>
      <ol className="mt-3 space-y-1.5 text-sm">
        {onboarding.steps.map((s) => {
          const view = stepStatusView(s.status);
          return (
            <li key={s.key} className="flex items-center gap-2">
              <span aria-hidden="true" className="w-4 text-center text-forest">{view.mark}</span>
              <span className={s.status === "done" || s.status === "skipped" ? "text-ink/50" : "text-ink"}>
                {s.title}
              </span>
              <span className="text-xs text-ink/40">
                {view.label}
                {s.required ? " · обов'язково" : ""}
              </span>
            </li>
          );
        })}
      </ol>
    </details>
  );
}
