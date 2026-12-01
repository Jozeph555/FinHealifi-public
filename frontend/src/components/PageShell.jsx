import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import api from "../services/api";
import { StepCompletionContext } from "../hooks/useStepCompletion";
import { cardNavigation, nextStepBanner } from "../utils/home";

// Обгортка сторінки функціоналу: зверху «← На головну». Якщо сторінку відкрито
// з головної, після успішної дії (complete/skip) — банер «Готово. Наступний
// крок: … →» або «Усе зроблено».
export default function PageShell({ children }) {
  const location = useLocation();
  const navigate = useNavigate();
  // Ознаку беремо під час відкриття сторінки: переходи за якорем у межах сторінки її не скидають.
  const [fromHome] = useState(() => location.state?.from === "home");
  const [step] = useState(() => location.state?.step ?? null);
  const [banner, setBanner] = useState(null);
  // Висота банера: на стільки ж збільшується нижній відступ сторінки, щоб банер
  // не закривав останні кнопки (зокрема збереження форм).
  const bannerRef = useRef(null);
  const [bannerHeight, setBannerHeight] = useState(0);
  useLayoutEffect(() => {
    const el = bannerRef.current;
    if (!banner || !el) {
      setBannerHeight(0);
      return undefined;
    }
    const measure = () => setBannerHeight(el.offsetHeight);
    measure();
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(el);
    return () => observer?.disconnect();
  }, [banner]);

  const complete = useCallback(async () => {
    if (!fromHome) return null;
    try {
      const res = await api.get("/home");
      const next = nextStepBanner(res.data.actions);
      setBanner(next);
      return next;
    } catch {
      return null;
    }
  }, [fromHome]);

  const skip = useCallback(
    async (stepKey, status) => {
      await api.post(`/steps/${stepKey}`, { status });
      return complete();
    },
    [complete]
  );

  const hideBanner = useCallback(() => setBanner(null), []);

  const value = useMemo(
    () => ({ fromHome, step, complete, skip, hideBanner }),
    [fromHome, step, complete, skip, hideBanner]
  );

  function goNext() {
    const { to, options } = cardNavigation(banner.action);
    setBanner(null);
    navigate(to, options);
  }

  return (
    <StepCompletionContext.Provider value={value}>
      <Link to="/" className="mb-4 inline-block text-sm text-ink/50 hover:text-forest">
        ← На головну
      </Link>
      {children}
      {banner && <div aria-hidden="true" style={{ height: bannerHeight }} />}
      {banner && (
        <div ref={bannerRef} className="fixed inset-x-0 bottom-0 z-30 px-4 pb-4" role="status">
          <div className="mx-auto flex max-w-4xl items-center gap-3 rounded-xl border border-sage/40 bg-white px-4 py-3 shadow-lg">
            {banner.action ? (
              <button type="button" onClick={goNext} className="min-w-0 flex-1 text-left text-sm text-ink">
                {banner.text} <span className="font-medium text-forest">→</span>
              </button>
            ) : (
              <Link to="/" className="min-w-0 flex-1 text-sm text-ink">
                {banner.text} <span className="font-medium text-forest">→</span>
              </Link>
            )}
            <button
              type="button"
              aria-label="Закрити"
              onClick={() => setBanner(null)}
              className="shrink-0 text-ink/40 hover:text-ink"
            >
              ×
            </button>
          </div>
        </div>
      )}
    </StepCompletionContext.Provider>
  );
}
