// Чисті функції сторінки «Спроможність». Перевірки — scripts/check_home.mjs.
import { parseExtraInput } from "./affordability.js";

// Найменше повних місяців історії, з якого показується панель.
export const CAPACITY_MIN_MONTHS = 3;

// Початкове значення поля перевірки: ?extra= з адреси (якщо коректне), інакше
// додатковий платіж прийнятого плану, інакше 0. Повертає рядок для поля вводу.
export function initialCapacityExtra(param, acceptedExtra) {
  if (param !== null && param !== undefined && param !== "" && parseExtraInput(param).value !== null) {
    return String(param);
  }
  if (Number.isFinite(acceptedExtra) && acceptedExtra >= 0) return String(Math.round(acceptedExtra));
  return "0";
}

// Куди веде «Перейти до плану →»: на «Борги» з тим значенням ?extra, з яким
// користувач прийшов, а не з введеним у полі перевірки.
export function planReturnUrl(initialParam) {
  const valid = initialParam !== null && initialParam !== undefined && initialParam !== ""
    && parseExtraInput(initialParam).value !== null;
  return valid ? `/debts?extra=${encodeURIComponent(initialParam)}#plan` : "/debts#plan";
}

// Що показати (поки нові дані вантажаться, лишаються попередні): "loading", "error", "empty" (замало свіжої історії — пояснення
// замість панелі) або "panel".
export function capacityView({ data, error }) {
  if (error) return "error";
  if (!data) return "loading";
  if (data.data_stale || (data.n_months_used ?? 0) < CAPACITY_MIN_MONTHS) return "empty";
  return "panel";
}

// Посилання з «Боргів» на «Спроможність» з поточним значенням поля плану.
export function capacityLink(extraInput) {
  const text = String(extraInput ?? "").trim();
  return text !== "" && parseExtraInput(text).value !== null ? `/capacity?extra=${encodeURIComponent(text)}` : "/capacity";
}
