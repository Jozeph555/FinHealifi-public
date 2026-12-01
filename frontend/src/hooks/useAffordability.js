import { useEffect, useState } from "react";
import api from "../services/api";
import { responseDetail } from "../utils/affordability";

// Калькулятор спроможності: додатковий платіж задає користувач; панель
// показує лише історію, без прогнозу і без рекомендованої суми.
const AFFORDABILITY_DEBOUNCE_MS = 500;
const AFFORDABILITY_MONTHS = 12;

// Історична спроможність для суми extraValue (null — сума некоректна, запиту немає):
// з debounce; попередній запит скасовується, тож у мережу йде тільки останнє значення.
export default function useAffordability(extraValue) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    if (extraValue === null) {
      setData(null);
      setError(null);
      return undefined;
    }
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setIsLoading(true);
      setError(null);
      try {
        const res = await api.get("/debt/affordability", {
          params: { extra: extraValue, months: AFFORDABILITY_MONTHS },
          signal: controller.signal,
        });
        setData(res.data);
      } catch (err) {
        if (controller.signal.aborted) return;
        setData(null);
        setError(responseDetail(err) || "Не вдалося отримати історію: сервер недоступний або сталася помилка.");
      } finally {
        if (!controller.signal.aborted) setIsLoading(false);
      }
    }, AFFORDABILITY_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [extraValue]);

  return { data, error, isLoading };
}
