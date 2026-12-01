import { useState } from "react";
import { Link } from "react-router-dom";
import { cardNavigation, moreActionsLabel, splitActions } from "../../utils/home";

// Картка — контейнер: основне посилання на сторінку і, окремо від нього, вторинна кнопка.
function ActionCard({ action, onSecondary, busy }) {
  const warning = action.severity === "warning";
  const { to, options } = cardNavigation(action);
  return (
    <li
      className={`rounded-xl border p-4 transition ${
        warning ? "border-gold bg-gold/15" : "border-ink/10 bg-white hover:border-forest"
      }`}
    >
      <Link to={to} state={options.state} className="flex w-full items-start justify-between gap-3 text-left">
        <span className="min-w-0">
          <span className="block font-medium text-ink">{action.title}</span>
          <span className="mt-0.5 block text-sm text-ink/60">{action.reason}</span>
        </span>
        <span aria-hidden="true" className="shrink-0 text-lg text-forest">→</span>
      </Link>
      {action.secondary && (
        <button
          type="button"
          disabled={busy}
          onClick={() => onSecondary(action)}
          className="mt-3 text-sm font-medium text-ink/80 underline decoration-ink/40 underline-offset-2 hover:text-ink hover:decoration-ink disabled:opacity-50"
        >
          {action.secondary.label}
        </button>
      )}
    </li>
  );
}

// До трьох карток дій, решта — під «Ще N дій». onSecondary(action) — єдина додаткова кнопка картки.
export default function ActionCards({ actions, onSecondary, busyKey }) {
  const [showAll, setShowAll] = useState(false);
  const { shown, hidden } = splitActions(actions);
  if (shown.length === 0) return null;
  const list = showAll ? [...shown, ...hidden] : shown;
  return (
    <section aria-label="Наступні дії" className="space-y-2">
      <h2 className="text-sm font-medium uppercase tracking-wide text-ink/50">Що зробити далі</h2>
      <ul className="space-y-2">
        {list.map((a) => (
          <ActionCard key={a.key} action={a} onSecondary={onSecondary} busy={busyKey === a.key} />
        ))}
      </ul>
      {hidden.length > 0 && (
        <button
          type="button"
          onClick={() => setShowAll((v) => !v)}
          className="text-sm font-medium text-forest hover:underline"
        >
          {showAll ? "Згорнути" : moreActionsLabel(hidden.length)}
        </button>
      )}
    </section>
  );
}
