// Чисті функції головного екрана: меню розділів, картки дій, смуга знайомства,
// розбір статичних відповідей, якорі сторінки «Борги» і вкладки сторінки «Активи».
// Перевірки — scripts/check_home.mjs.

// Усі розділи застосунку для меню «Усі розділи» в шапці.
export const SECTIONS = [
  { to: "/", label: "Головна" },
  { to: "/dashboard", label: "Огляд плану" },
  { to: "/debts", label: "Борги" },
  { to: "/capacity", label: "Спроможність" },
  { to: "/transactions", label: "Транзакції" },
  { to: "/assets", label: "Активи" },
];

// Скільки карток дій видно одразу; решта — під «Ще N дій».
export const VISIBLE_ACTIONS = 3;

// Ділить дії на видимі й сховані під «Ще N дій».
export function splitActions(actions, visible = VISIBLE_ACTIONS) {
  const list = Array.isArray(actions) ? actions : [];
  return { shown: list.slice(0, visible), hidden: list.slice(visible) };
}

// Підпис «Ще N дій» з правильною формою слова.
export function moreActionsLabel(n) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  let word = "дій";
  if (mod10 === 1 && mod100 !== 11) word = "дія";
  else if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) word = "дії";
  return `Ще ${n} ${word}`;
}

// Відсоток заповнення смуги знайомства (0–100, ціле).
export function progressPercent(onboarding) {
  if (!onboarding || !onboarding.total) return 0;
  return Math.round((Math.min(onboarding.done, onboarding.total) / onboarding.total) * 100);
}

// Позначка й підпис статусу кроку знайомства.
export const STEP_STATUS = {
  done: { mark: "✓", label: "виконано" },
  current: { mark: "→", label: "зараз" },
  pending: { mark: "○", label: "далі" },
  skipped: { mark: "–", label: "пропущено" },
};

export function stepStatusView(status) {
  return STEP_STATUS[status] ?? STEP_STATUS.pending;
}

// Рядки смуги стану: null, якщо summary немає (ще немає боргів).
export function statusStripRows(summary, formatUah, monthName) {
  if (!summary) return null;
  const rows = [{ key: "total", label: "Загальний борг", value: formatUah(summary.total_debt) }];
  if (summary.due_this_month !== null && summary.due_this_month !== undefined) {
    rows.push({
      key: "month",
      label: "Цього місяця",
      value: `сплачено ${formatUah(summary.paid_this_month ?? 0)} з ${formatUah(summary.due_this_month)}`,
    });
  }
  const payoff = summary.payoff_date ? monthName(summary.payoff_date) : null;
  if (payoff) rows.push({ key: "payoff", label: "Закриття боргів", value: payoff });
  return rows;
}

// Розбирає статичну відповідь (обмежений Markdown: абзаци, нумеровані
// списки «1. …», **жирний**) у блоки для рендера без бібліотек.
// Блок: { type: "p", parts } або { type: "ol", items: [parts] }; parts — [{ text, bold }].
export function markdownBlocks(markdown) {
  const blocks = [];
  for (const chunk of String(markdown ?? "").split(/\n{2,}/)) {
    const lines = chunk.split("\n").map((l) => l.trim()).filter(Boolean);
    if (lines.length === 0) continue;
    if (lines.every((l) => /^\d+\.\s+/.test(l))) {
      blocks.push({ type: "ol", items: lines.map((l) => inlineParts(l.replace(/^\d+\.\s+/, ""))) });
    } else {
      blocks.push({ type: "p", parts: inlineParts(lines.join(" ")) });
    }
  }
  return blocks;
}

export function inlineParts(text) {
  const parts = [];
  const re = /\*\*(.+?)\*\*/g;
  let last = 0;
  let m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push({ text: text.slice(last, m.index), bold: false });
    parts.push({ text: m[1], bold: true });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last), bold: false });
  return parts;
}

// Якорі сторінки «Борги»: хеш → id елемента. Елемент-<details> перед
// прокручуванням розгортається. null — хеш не веде до відомої секції.
const DEBTS_ANCHORS = {
  "#debts": "debts-list",
  "#build": "plan-build",
  "#plan": "plan",
  "#plan-fact": "plan-fact",
  "#add-debt": "add-debt",
};

export function sectionForHash(hash) {
  return DEBTS_ANCHORS[hash] ?? null;
}

// Секція для якоря з урахуванням стану: без чернетки плану #plan веде до
// побудови плану («Побудувати план»), з чернеткою — до «План погашення», де її приймають.
export function debtsAnchorTarget(hash, hasDraft) {
  const id = sectionForHash(hash);
  return id === "plan" && !hasDraft ? "plan-build" : id;
}

// Смуга якорів над блоками сторінки «Борги». «Факт» є лише за прийнятого плану,
// бо без нього блоку «План і факт» на сторінці немає.
export function debtsAnchorBar(hasAcceptedPlan) {
  const items = [
    { hash: "#debts", label: "Борги" },
    { hash: "#build", label: "Побудувати план" },
  ];
  if (hasAcceptedPlan) items.push({ hash: "#plan-fact", label: "Факт" });
  return items;
}

// Куди перейти після успішної побудови плану: та сама адреса з якорем #plan
// (з чернеткою він веде до «План погашення» з результатом).
export function planBuiltNavigation(search) {
  return { search: search ?? "", hash: "#plan" };
}

// Коротке підтвердження над результатом щойно побудованого плану.
export function planBuiltNotice(plan) {
  if (!plan) return null;
  const months = plan.months_to_payoff;
  if (months) return `План побудовано: борги закриються за ${months} міс. Перевір розрахунок нижче.`;
  return "План побудовано, але за цей платіж борги не закриваються за горизонт розрахунку. Перевір розрахунок нижче.";
}

// Дії користувача (зокрема клік), що скасовують повторну прокрутку до якоря.
export const USER_SCROLL_EVENTS = ["wheel", "touchstart", "keydown", "pointerdown"];

// Банер після успішної дії на сторінці, відкритій з головної: наступний крок
// (перша дія з GET /home) або «Усе зроблено», якщо дій не лишилося.
export function nextStepBanner(actions) {
  const next = Array.isArray(actions) && actions.length ? actions[0] : null;
  return next
    ? { text: `Готово. Наступний крок: ${next.title}`, action: next }
    : { text: "Усе зроблено", action: null };
}

// Стан для переходу з картки: сторінка знає, що прийшли з головної, і який крок.
export function cardNavigation(action) {
  return { to: action.route, options: { state: { from: "home", step: action.key } } };
}

// Ліва координата випадного меню: правий край меню — під правим краєм кнопки,
// але все меню лишається в межах екрана з відступом gutter.
export function menuLeft(buttonRight, menuWidth, viewportWidth, gutter = 16) {
  const width = Math.min(menuWidth, viewportWidth - 2 * gutter);
  const preferred = buttonRight - width;
  return Math.max(gutter, Math.min(preferred, viewportWidth - gutter - width));
}

// Чи меню треба закрити за подією клавіатури.
export function isCloseKey(event) {
  return event?.key === "Escape" || event?.key === "Esc";
}

// Вкладки сторінки «Активи»: ?tab=loans — «Мені винні», інакше — «Активи».
export const ASSET_TABS = [
  { key: "assets", label: "Активи" },
  { key: "loans", label: "Позики (мені винні)" },
];

export function assetsTab(tabParam) {
  return tabParam === "loans" ? "loans" : "assets";
}

// Параметри адреси для вкладки: «Мені винні» — лише tab=loans, «Активи» — без
// tab, решта параметрів (зокрема add=1) зберігається.
export function assetsTabSearch(params, tab) {
  if (tab === "loans") return new URLSearchParams({ tab: "loans" });
  const next = new URLSearchParams(params);
  next.delete("tab");
  return next;
}
