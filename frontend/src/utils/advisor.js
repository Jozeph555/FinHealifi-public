// Чисті функції радника, спільні для сторінки «Радник» і стрічки на головній.

// Запасний текст, якщо сервер не відповів (мережа) або відповідь без detail.
export const ADVISOR_FALLBACK_ERROR = "Не вдалося отримати відповідь.";

// Текст помилки POST /advisor/answer для користувача: detail із відповіді сервера
// (504 — таймаут моделі, 503 — модель недоступна, 500 — інша помилка; тексти
// формує бекенд), інакше запасний текст.
export function advisorErrorText(err) {
  return err?.response?.data?.detail || ADVISOR_FALLBACK_ERROR;
}

// Тіло POST /advisor/answer: лише запитання користувача.
export function advisorPayload(question) {
  return { question };
}

// Речення над полем вводу на головній: радник відповідає за планом платежів,
// тож без плану (ні прийнятого, ні чернетки) про борги він не розповість.
export const ADVISOR_NO_PLAN_NOTE =
  "Радник відповідає про твій план платежів. Щоб він розповів про борги, спершу склади план";

// Речення для блоку радника за даними GET /home: є активні борги (summary не null),
// а плану немає (has_plan === false); інакше null.
export function advisorPlanNote(home) {
  return home?.summary && home.has_plan === false ? ADVISOR_NO_PLAN_NOTE : null;
}
