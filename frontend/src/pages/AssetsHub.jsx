import { useSearchParams } from "react-router-dom";
import Assets from "./Assets";
import Loans from "./Loans";
import useStepCompletion from "../hooks/useStepCompletion";
import { ASSET_TABS, assetsTab, assetsTabSearch } from "../utils/home";

// Сторінка /assets з вкладками «Активи» і «Позики (мені винні)»; вкладка — у параметрі ?tab.
// Перемикання вкладки ховає банер наступного кроку.
export default function AssetsHub() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = assetsTab(searchParams.get("tab"));
  const { hideBanner } = useStepCompletion();

  function selectTab(key) {
    if (key === tab) return;
    hideBanner();
    setSearchParams(assetsTabSearch(searchParams, key), { replace: true });
  }

  return (
    <div className="space-y-6">
      <div role="tablist" aria-label="Активи і позики" className="flex gap-1 border-b border-ink/10">
        {ASSET_TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            id={`tab-${t.key}`}
            aria-selected={tab === t.key}
            aria-controls={`tabpanel-${t.key}`}
            onClick={() => selectTab(t.key)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium transition ${
              tab === t.key ? "border-forest text-forest" : "border-transparent text-ink/60 hover:text-ink"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`tabpanel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "loans" ? <Loans /> : <Assets />}
      </div>
    </div>
  );
}
