// Підписи рахунків Monobank для вибору перед синхронізацією. Перевірки — scripts/check_home.mjs.

// Тип рахунку з відповіді POST /mono/connect → назва українською; невідомий тип показується як є.
export const MONO_ACCOUNT_TYPES = {
  black: "Чорна картка",
  white: "Біла картка",
  platinum: "Платинова картка",
  iron: "Залізна картка",
  fop: "Рахунок ФОП",
  yellow: "Жовта картка",
  eAid: "єПідтримка",
};

// «Чорна картка · UAH · •••• 1234»; частини без даних пропускаються.
// Без жодних даних — id рахунку, як раніше.
export function monoAccountLabel(summary, id) {
  if (!summary) return id;
  const parts = [];
  if (summary.type) parts.push(MONO_ACCOUNT_TYPES[summary.type] ?? summary.type);
  if (summary.currency) parts.push(summary.currency);
  if (summary.pan_last4) parts.push(`•••• ${summary.pan_last4}`);
  return parts.length ? parts.join(" · ") : id;
}

// Опис рахунків з відповіді POST /mono/connect за id (порожній, якщо поля accounts немає).
export function monoAccountsById(accounts) {
  return Object.fromEntries((Array.isArray(accounts) ? accounts : []).map((a) => [a.id, a]));
}

export const UNSUPPORTED_CURRENCY_NOTE = "Не підтримується: лише гривневі рахунки";
export const FOP_ACCOUNT_NOTE = "Бізнес-рахунок: суми додадуться до побутових";

// Стан рахунку на екрані вибору. Синхронізуються лише гривневі рахунки, тож
// рахунок в іншій валюті (або без коду валюти) недоступний і не позначений.
// Рахунок ФОП доступний, але за замовчуванням не позначений. Без опису рахунку
// (summary немає) — доступний і позначений, як раніше.
export function monoAccountOption(summary) {
  if (!summary) return { supported: true, defaultSelected: true, note: null };
  if (summary.currency !== "UAH") {
    return { supported: false, defaultSelected: false, note: UNSUPPORTED_CURRENCY_NOTE };
  }
  if (summary.type === "fop") return { supported: true, defaultSelected: false, note: FOP_ACCOUNT_NOTE };
  return { supported: true, defaultSelected: true, note: null };
}

// Рахунки, позначені одразу після підключення токена (у порядку accountIds).
export function initialMonoSelection(accountIds, byId) {
  return (accountIds ?? []).filter((id) => monoAccountOption(byId?.[id]).defaultSelected);
}
