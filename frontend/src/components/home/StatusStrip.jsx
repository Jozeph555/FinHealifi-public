import { formatUah } from "../../utils/money";
import { monthNameUk } from "../../utils/planFact";
import { statusStripRows } from "../../utils/home";

// Смуга стану: загальний борг, платежі цього місяця, закриття боргів. Без summary не рендериться.
export default function StatusStrip({ summary }) {
  const rows = statusStripRows(summary, formatUah, monthNameUk);
  if (!rows) return null;
  return (
    <section aria-label="Стан боргів" className="rounded-xl border border-ink/10 bg-white p-4">
      <dl className="grid gap-3 sm:grid-cols-3">
        {rows.map((r) => (
          <div key={r.key} className="min-w-0">
            <dt className="text-xs text-ink/50">{r.label}</dt>
            <dd className="font-mono text-sm text-ink">{r.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
