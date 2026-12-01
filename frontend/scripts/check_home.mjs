// Перевірка чистих функцій src/utils/home.js, advisor.js, capacity.js, monobank.js і importSummary.js
// без тестового фреймворку.
// Запуск з frontend/: npm run check:home (або node scripts/check_home.mjs).
// Кожна перевірка — assert; перша невдала зупиняє скрипт з ненульовим кодом виходу.
import assert from "node:assert/strict";

import * as h from "../src/utils/home.js";
import * as adv from "../src/utils/advisor.js";
import * as cap from "../src/utils/capacity.js";
import * as mono from "../src/utils/monobank.js";
import { importSummaryLines } from "../src/utils/importSummary.js";
import { formatUah } from "../src/utils/money.js";
import { monthNameUk } from "../src/utils/planFact.js";

const plain = (text) => String(text).replace(/[\u00A0\u202F]/g, " ");

// --- меню «Усі розділи»: лише сторінки; план, факт, позики й імпорт — з інших місць ---
const targets = h.SECTIONS.map((s) => s.to);
assert.deepEqual(targets, ["/", "/dashboard", "/debts", "/capacity", "/transactions", "/assets"]);
assert.equal(h.SECTIONS.find((s) => s.label === "Спроможність").to, "/capacity");
for (const gone of ["/advisor", "/loans", "/onboarding", "/debts#plan", "/debts#plan-fact"]) {
  assert.ok(!targets.includes(gone), `у меню лишився ${gone}`);
}
assert.equal(new Set(targets).size, targets.length);

// --- якорі сторінки «Борги» ---
assert.equal(h.sectionForHash("#plan"), "plan");
assert.equal(h.sectionForHash("#plan-fact"), "plan-fact");
assert.equal(h.sectionForHash("#add-debt"), "add-debt");
assert.equal(h.sectionForHash("#debts"), "debts-list");
assert.equal(h.sectionForHash("#build"), "plan-build");
assert.equal(h.sectionForHash("#capacity"), null);
assert.equal(h.debtsAnchorTarget("#plan", false), "plan-build");
assert.equal(h.debtsAnchorTarget("#plan", true), "plan");
assert.equal(h.debtsAnchorTarget("#plan-fact", false), "plan-fact");
assert.equal(h.debtsAnchorTarget("#build", true), "plan-build");
assert.equal(h.debtsAnchorTarget("", true), null);
assert.equal(h.sectionForHash(""), null);
assert.equal(h.sectionForHash("#other"), null);

// --- смуга якорів на /debts: «Факт» лише за прийнятого плану; кожен пункт — відома секція ---
assert.deepEqual(h.debtsAnchorBar(false).map((i) => i.label), ["Борги", "Побудувати план"]);
assert.deepEqual(h.debtsAnchorBar(true).map((i) => i.label), ["Борги", "Побудувати план", "Факт"]);
for (const item of h.debtsAnchorBar(true)) {
  assert.ok(h.sectionForHash(item.hash), `невідомий якір ${item.hash}`);
}

// --- після побудови плану: прокрутка до результату й підтвердження ---
assert.deepEqual(h.planBuiltNavigation("?extra=1500"), { search: "?extra=1500", hash: "#plan" });
assert.deepEqual(h.planBuiltNavigation(undefined), { search: "", hash: "#plan" });
// Із чернеткою (щойно побудований план) #plan веде саме до «План погашення».
assert.equal(h.debtsAnchorTarget(h.planBuiltNavigation("").hash, true), "plan");
assert.equal(
  h.planBuiltNotice({ months_to_payoff: 14 }),
  "План побудовано: борги закриються за 14 міс. Перевір розрахунок нижче."
);
assert.ok(h.planBuiltNotice({ months_to_payoff: null }).startsWith("План побудовано, але"));
assert.equal(h.planBuiltNotice(null), null);

// --- вкладки сторінки «Активи» ---
assert.deepEqual(h.ASSET_TABS.map((t) => t.label), ["Активи", "Позики (мені винні)"]);
assert.equal(h.assetsTab("loans"), "loans");
assert.equal(h.assetsTab(null), "assets");
assert.equal(h.assetsTab("other"), "assets");
assert.equal(h.assetsTabSearch(new URLSearchParams("add=1"), "loans").toString(), "tab=loans");
assert.equal(h.assetsTabSearch(new URLSearchParams("tab=loans"), "assets").toString(), "");
// ?add=1 на вкладці «Активи» зберігається (крок assets з головної).
assert.equal(h.assetsTabSearch(new URLSearchParams("add=1"), "assets").toString(), "add=1");

// --- положення меню в межах екрана ---
assert.equal(h.menuLeft(359, 224, 375), 135); // кнопка праворуч: правий край меню під кнопкою
assert.equal(h.menuLeft(150, 224, 375), 16); // кнопка ліворуч: меню не виходить за лівий край
assert.equal(h.menuLeft(370, 224, 375), 135); // і за правий
assert.equal(h.menuLeft(100, 400, 375), 16); // вужчий за меню екран
for (const right of [0, 60, 200, 375]) {
  const left = h.menuLeft(right, 224, 375);
  assert.ok(left >= 16 && left + 224 <= 375 - 16, `меню поза екраном для кнопки ${right}`);
}

assert.deepEqual(h.USER_SCROLL_EVENTS, ["wheel", "touchstart", "keydown", "pointerdown"]);

// --- Esc закриває меню ---
assert.equal(h.isCloseKey({ key: "Escape" }), true);
assert.equal(h.isCloseKey({ key: "Esc" }), true);
assert.equal(h.isCloseKey({ key: "Enter" }), false);
assert.equal(h.isCloseKey(undefined), false);

// --- картки дій ---
const actions = ["a", "b", "c", "d", "e"].map((key, i) => ({ key, route: `/r${i}`, priority: 100 - i }));
assert.deepEqual(h.splitActions(actions).shown.map((a) => a.key), ["a", "b", "c"]);
assert.deepEqual(h.splitActions(actions).hidden.map((a) => a.key), ["d", "e"]);
assert.deepEqual(h.splitActions([]), { shown: [], hidden: [] });
assert.deepEqual(h.splitActions(null), { shown: [], hidden: [] });
assert.equal(h.moreActionsLabel(1), "Ще 1 дія");
assert.equal(h.moreActionsLabel(2), "Ще 2 дії");
assert.equal(h.moreActionsLabel(5), "Ще 5 дій");
assert.equal(h.moreActionsLabel(11), "Ще 11 дій");
assert.equal(h.moreActionsLabel(22), "Ще 22 дії");
assert.deepEqual(h.cardNavigation({ key: "plan", route: "/debts#plan" }), {
  to: "/debts#plan",
  options: { state: { from: "home", step: "plan" } },
});

// --- банер після дії ---
const nextAction = { key: "plan", title: "Склади й прийми план", route: "/debts#plan" };
assert.deepEqual(h.nextStepBanner([nextAction, { key: "assets" }]),
  { text: "Готово. Наступний крок: Склади й прийми план", action: nextAction });
assert.deepEqual(h.nextStepBanner([]), { text: "Усе зроблено", action: null });
assert.deepEqual(h.nextStepBanner(undefined), { text: "Усе зроблено", action: null });

// --- смуга знайомства ---
assert.equal(h.progressPercent({ done: 2, total: 4 }), 50);
assert.equal(h.progressPercent({ done: 0, total: 0 }), 0);
assert.equal(h.progressPercent(null), 0);
assert.equal(h.progressPercent({ done: 5, total: 4 }), 100);
assert.equal(h.stepStatusView("done").mark, "✓");
assert.equal(h.stepStatusView("skipped").label, "пропущено");
assert.equal(h.stepStatusView("невідомий").mark, "○");

// --- смуга стану ---
assert.equal(h.statusStripRows(null, formatUah, monthNameUk), null);
const full = h.statusStripRows(
  { total_debt: 90406.15, due_this_month: 7933.28, paid_this_month: 0, payoff_date: "2027-11" },
  formatUah, monthNameUk,
);
assert.deepEqual(full.map((r) => r.key), ["total", "month", "payoff"]);
assert.equal(plain(full[0].value), "90 406 грн");
assert.equal(plain(full[1].value), "сплачено 0 грн з 7 933 грн");
assert.equal(full[2].value, "листопад 2027 р.");
const noPlan = h.statusStripRows(
  { total_debt: 12345, due_this_month: null, paid_this_month: null, payoff_date: null }, formatUah, monthNameUk,
);
assert.deepEqual(noPlan.map((r) => r.key), ["total"]);

// --- статичні відповіді ---
const blocks = h.markdownBlocks("Перший абзац\nпродовження.\n\n1. **Борги**: залишок.\n2. План.\n\nКінець.");
assert.equal(blocks.length, 3);
assert.deepEqual(blocks[0], { type: "p", parts: [{ text: "Перший абзац продовження.", bold: false }] });
assert.equal(blocks[1].type, "ol");
assert.deepEqual(blocks[1].items[0], [{ text: "Борги", bold: true }, { text: ": залишок.", bold: false }]);
assert.deepEqual(blocks[1].items[1], [{ text: "План.", bold: false }]);
assert.deepEqual(h.markdownBlocks(""), []);
assert.deepEqual(h.inlineParts("**a** і **b**"), [
  { text: "a", bold: true }, { text: " і ", bold: false }, { text: "b", bold: true },
]);

// --- радник: тіло запиту й тексти помилок ---
assert.deepEqual(adv.advisorPayload("Скільки я переплачу?"), { question: "Скільки я переплачу?" });
const httpError = (status, detail) => ({ response: { status, data: detail === undefined ? {} : { detail } } });
const TIMEOUT = "Радник не встиг відповісти. Спробуй ще раз за хвилину.";
const UNAVAILABLE = "Радник зараз недоступний. Спробуй ще раз трохи пізніше.";
const FAILED = "Не вдалося отримати відповідь радника. Спробуй ще раз пізніше.";
assert.equal(adv.advisorErrorText(httpError(504, TIMEOUT)), TIMEOUT);
assert.equal(adv.advisorErrorText(httpError(503, UNAVAILABLE)), UNAVAILABLE);
assert.equal(adv.advisorErrorText(httpError(500, FAILED)), FAILED);
assert.equal(adv.advisorErrorText(httpError(502)), adv.ADVISOR_FALLBACK_ERROR); // без detail
assert.equal(adv.advisorErrorText({ message: "Network Error" }), adv.ADVISOR_FALLBACK_ERROR); // мережа
assert.equal(adv.advisorErrorText(undefined), adv.ADVISOR_FALLBACK_ERROR);
assert.equal(adv.ADVISOR_FALLBACK_ERROR, "Не вдалося отримати відповідь.");

console.log("home.js: усі перевірки пройдено");

// --- сторінка «Спроможність» ---
assert.equal(cap.initialCapacityExtra("1500", 3000), "1500");
assert.equal(cap.initialCapacityExtra(null, 3000.4), "3000");
assert.equal(cap.initialCapacityExtra("abc", 2000), "2000");
assert.equal(cap.initialCapacityExtra("", null), "0");
assert.equal(cap.initialCapacityExtra(undefined, undefined), "0");
// Повернення на «Борги» залежить лише від значення, з яким прийшли, а не від поля перевірки.
assert.equal(cap.planReturnUrl("1500"), "/debts?extra=1500#plan");
assert.equal(cap.planReturnUrl(null), "/debts#plan");
assert.equal(cap.planReturnUrl("-5"), "/debts#plan");
assert.equal(cap.planReturnUrl.length, 1);
const empty = { n_months_used: 0, data_stale: false, months: [], facts_sentence: null };
assert.equal(cap.capacityView({ data: empty }), "empty");
assert.equal(cap.capacityView({ data: { ...empty, n_months_used: 2 } }), "empty");
assert.equal(cap.capacityView({ data: { ...empty, n_months_used: 12, data_stale: true } }), "empty");
assert.equal(cap.capacityView({ data: { ...empty, n_months_used: 12 } }), "panel");
assert.equal(cap.capacityView({ data: null }), "loading");
assert.equal(cap.capacityView({ data: null, error: "x" }), "error");

// --- підписи рахунків Monobank (вигадані дані) ---
assert.equal(mono.monoAccountLabel({ type: "black", currency: "UAH", pan_last4: "1234" }, "acc-1"),
  "Чорна картка · UAH · •••• 1234");
assert.equal(mono.monoAccountLabel({ type: "fop", currency: "USD", pan_last4: null }, "acc-2"), "Рахунок ФОП · USD");
assert.equal(mono.monoAccountLabel({ type: "eAid", currency: "UAH", pan_last4: "0001" }, "x"), "єПідтримка · UAH · •••• 0001");
assert.equal(mono.monoAccountLabel({ type: "madeup", currency: "985", pan_last4: null }, "x"), "madeup · 985");
for (const [type, label] of Object.entries({ white: "Біла картка", platinum: "Платинова картка",
  iron: "Залізна картка", yellow: "Жовта картка" })) {
  assert.equal(mono.monoAccountLabel({ type }, "x"), label);
}
assert.equal(mono.monoAccountLabel(undefined, "acc-3"), "acc-3");
assert.equal(mono.monoAccountLabel({ type: null, currency: null, pan_last4: null }, "acc-4"), "acc-4");
assert.deepEqual(Object.keys(mono.monoAccountsById([{ id: "a" }, { id: "b" }])), ["a", "b"]);
assert.deepEqual(mono.monoAccountsById(undefined), {});

// Не-гривневі (і без коду валюти) — недоступні й не позначені; ФОП — доступний, але не позначений.
const uahCard = { id: "a1", type: "black", currency: "UAH", pan_last4: "1234" };
const usdCard = { id: "a2", type: "white", currency: "USD", pan_last4: "5678" };
const eurCard = { id: "a3", type: "black", currency: "EUR", pan_last4: null };
const noCode = { id: "a4", type: "black", currency: null, pan_last4: null };
const fop = { id: "a5", type: "fop", currency: "UAH", pan_last4: null };
const fopUsd = { id: "a6", type: "fop", currency: "USD", pan_last4: null };
assert.deepEqual(mono.monoAccountOption(uahCard), { supported: true, defaultSelected: true, note: null });
for (const acc of [usdCard, eurCard, noCode, fopUsd]) {
  assert.deepEqual(mono.monoAccountOption(acc),
    { supported: false, defaultSelected: false, note: "Не підтримується: лише гривневі рахунки" });
}
assert.deepEqual(mono.monoAccountOption(fop),
  { supported: true, defaultSelected: false, note: "Бізнес-рахунок: суми додадуться до побутових" });
assert.deepEqual(mono.monoAccountOption(undefined), { supported: true, defaultSelected: true, note: null });
const byId = mono.monoAccountsById([uahCard, usdCard, eurCard, noCode, fop, fopUsd]);
assert.deepEqual(mono.initialMonoSelection(["a1", "a2", "a3", "a4", "a5", "a6"], byId), ["a1"]);
// Без опису рахунків (старий формат відповіді) — обрані всі, як раніше.
assert.deepEqual(mono.initialMonoSelection(["x", "y"], {}), ["x", "y"]);
assert.deepEqual(mono.initialMonoSelection(undefined, byId), []);

// --- радник на головній: речення для боргів без плану ---
const NOTE = "Радник відповідає про твій план платежів. Щоб він розповів про борги, спершу склади план";
assert.equal(adv.ADVISOR_NO_PLAN_NOTE, NOTE);
const withDebts = { summary: { total_debt: 1000 } };
assert.equal(adv.advisorPlanNote({ ...withDebts, has_plan: false }), NOTE); // борги є, плану немає
assert.equal(adv.advisorPlanNote({ ...withDebts, has_plan: true }), null); // план є — блок без змін
assert.equal(adv.advisorPlanNote({ summary: null, has_plan: false }), null); // боргів немає
assert.equal(adv.advisorPlanNote({ ...withDebts }), null); // старий формат без has_plan
assert.equal(adv.advisorPlanNote(undefined), null);

// --- підсумок імпорту ---
assert.deepEqual(importSummaryLines({ created: 5, skipped: 0, duplicates_removed: 5 }),
  ["Нових транзакцій немає: усі 5 уже були додані раніше."]);
assert.deepEqual(importSummaryLines({ created: 5, skipped: 2, duplicates_removed: 5 }),
  ["Нових транзакцій немає: усі 5 уже були додані раніше.", "Пропущено рядків: 2."]);
assert.deepEqual(importSummaryLines({ created: 5, skipped: 0, duplicates_removed: 2 }), [
  "Імпортовано 5 транзакцій.",
  "З них 2 виявилися дублікатами вже наявних транзакцій — видалено автоматично.",
]);
assert.deepEqual(importSummaryLines({ created: 5, skipped: 1, duplicates_removed: 0 }),
  ["Імпортовано 5 транзакцій, пропущено 1."]);
assert.deepEqual(importSummaryLines({ created: 0, skipped: 3, duplicates_removed: 0 }),
  ["Імпортовано 0 транзакцій, пропущено 3."]);

console.log("advisor.js (речення без плану): усі перевірки пройдено");
console.log("importSummary.js: усі перевірки пройдено");
console.log("capacity.js: усі перевірки пройдено");
console.log("monobank.js: усі перевірки пройдено");
