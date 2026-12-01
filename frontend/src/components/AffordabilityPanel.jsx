import { formatMonth } from "../utils/affordability";
import { formatUah } from "../utils/money";

// Панель історичної спроможності: скільки місяців вільний потік був не менший
// за суму, медіана, мінімум, максимум і помісячний ряд.
export default function AffordabilityPanel({ data, extraValue }) {
  const hasSummary = data.count_ge_extra !== null && data.count_ge_extra !== undefined;
  const maxAbs = Math.max(1, ...data.months.map((m) => Math.abs(m.fcf_uah)));
  return (
    <div className="space-y-3 text-sm">
      {data.data_stale && (
        <p className="rounded-lg bg-gold/15 px-3 py-2 text-xs text-ink/80">
          ⚠ Дані застарілі: останні повні місяці з транзакціями давно минули — синхронізуй або
          імпортуй транзакції.
        </p>
      )}

      {hasSummary ? (
        <>
          <p className="text-ink">
            У <span className="font-semibold">{data.count_ge_extra}</span> із{" "}
            <span className="font-semibold">{data.n_months_used}</span> місяців вільний грошовий
            потік (після обов'язкових платежів) був не менший за {formatUah(extraValue)}.
          </p>
          <dl className="grid grid-cols-3 gap-2 text-xs">
            {[
              ["Медіана", data.median],
              ["Мінімум", data.min],
              ["Максимум", data.max],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-ink/50">{label}</dt>
                <dd className="whitespace-nowrap font-mono text-ink">{formatUah(value)}</dd>
              </div>
            ))}
          </dl>
          <ul className="space-y-1">
            {data.months.map((m) => {
              const below = m.fcf_uah < extraValue;
              return (
                <li key={m.month} className="flex items-center gap-2 text-xs">
                  <span className="w-14 shrink-0 font-mono text-ink/60">{formatMonth(m.month)}</span>
                  <span className="h-2 min-w-0 flex-1 rounded bg-ink/5">
                    <span
                      className={`block h-2 rounded ${below ? "bg-brick/60" : "bg-sage/70"}`}
                      style={{ width: `${(Math.abs(m.fcf_uah) / maxAbs) * 100}%` }}
                    />
                  </span>
                  <span className="shrink-0 whitespace-nowrap text-right font-mono text-ink sm:w-28">
                    {formatUah(m.fcf_uah)}
                  </span>
                  {/* На вузькому екрані — лише позначка, повний підпис з sm. */}
                  <span
                    className={`shrink-0 whitespace-nowrap sm:w-28 ${below ? "text-brick" : "text-ink/50"}`}
                    title={below ? "менше за суму" : "не менше"}
                  >
                    <span className="sm:hidden">{below ? "✗" : "✓"}</span>
                    <span className="hidden sm:inline">{below ? "✗ менше за суму" : "✓ не менше"}</span>
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      ) : null}

      {data.explanation && <p className="text-xs text-ink/70">{data.explanation}</p>}
      <p className="text-xs font-medium text-ink/70">{data.disclaimer}</p>
    </div>
  );
}
