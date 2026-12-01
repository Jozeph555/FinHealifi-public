"""
Витягування й зіставлення чисел у відповідях AI-радника для живого тесту.

Реалізація незалежна від перевірки в app/services/llm_advisor.py: модуль нічого
не імпортує з app/. Текст розбирається на типізовані згадки (Mention):

- значущі: money (гроші), percent, date (день, місяць, рік), month (місяць з роком);
- малі: duration («36 міс.», «2 роки»), ordinal («12-й»), year (окремий рік),
  month_noyear («у листопаді»), date_noyear («1 грудня»), bare (число без прив'язки).

Нормалізація: пробіл, NBSP і вузький NBSP між тисячами; десяткова кома;
«тис.»/«млн» множать значення й дають допуск у половину останнього показаного
розряду; знак мінус відкидається (порівнюється модуль). Кома з рівно трьома
цифрами після неї («12,345») неоднозначна: пробуються обидва прочитання
(12.345 і 12345), згадка позначається ambiguous.

Запуск: python -m scripts.advisor_numbers --examples — таблиця прикладів
нормалізації з перевіркою очікуваних результатів.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field

SIGNIFICANT_KINDS = ("money", "percent", "date", "month")
SMALL_KINDS = ("duration", "ordinal", "year", "month_noyear", "date_noyear", "bare")

# Точність порівняння значень без масштабу.
EXACT_TOLERANCE = 0.001

_SP = "[   ]"
_MONTH_FORMS = (
    r"січ(?:ень|ня|ні)", r"лют(?:ий|ого|ому)", r"берез(?:ень|ня|ні)", r"квіт(?:ень|ня|ні)",
    r"трав(?:ень|ня|ні)", r"черв(?:ень|ня|ні)", r"лип(?:ень|ня|ні)", r"серп(?:ень|ня|ні)",
    r"верес(?:ень|ня|ні)", r"жовт(?:ень|ня|ні)", r"листопад(?:а|і)?", r"груд(?:ень|ня|ні)",
)
_EN_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
              "september", "october", "november", "december")
_MONTH_ALT = "|".join(f"(?:{m})" for m in _MONTH_FORMS)
_MONTH_WORD_RE = re.compile(rf"(?<!\w)(?:{_MONTH_ALT})(?!\w)", re.IGNORECASE)
_EN_MONTH_WORD_RE = re.compile(rf"(?<!\w)(?:{'|'.join(_EN_MONTHS)})(?!\w)", re.IGNORECASE)
_YEAR_SUFFIX = r"(?:\s*(?:р\.|р\b|року|рік))?"

_DATE_DOTTED_RE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})(?:-(\d{2}))?(?![\d])")
_DAY_MONTH_RE = re.compile(
    rf"(?<![\d\w])(\d{{1,2}})(?:-?го)?{_SP}+({_MONTH_ALT})(?!\w)(?:{_SP}+(\d{{4}}){_YEAR_SUFFIX})?",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(rf"(?<!\w)({_MONTH_ALT})(?!\w){_SP}+(\d{{4}}){_YEAR_SUFFIX}", re.IGNORECASE)
_EN_DATE_RE = re.compile(
    rf"(?<!\w)(?:(\d{{1,2}})\s+)?({'|'.join(_EN_MONTHS)})(?:\s+(\d{{1,2}}),?)?(?:\s+(\d{{4}}))?(?!\w)",
    re.IGNORECASE,
)

_NUMBER_RE = re.compile(
    rf"(?<![\w\d.,])([-−–]\s?)?"
    rf"(\d{{1,3}}(?:{_SP}\d{{3}})+(?:[.,]\d+)?"   # 12 345 / 12 345,67
    rf"|\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?"         # 12,345 / 1,234,567 / 1,234.5
    rf"|\d+(?:[.,]\d+)?)"                          # 36 / 3,5 / 12.5
    rf"(?![\d])"
)
_SCALE_RE = re.compile(r"^\s*(тис\.?|тисяч\w*|млн\.?|мільйон\w*)", re.IGNORECASE)
_MONEY_AFTER_RE = re.compile(r"^\s*(?:тис\.?|тисяч\w*|млн\.?|мільйон\w*)?\s*(?:грн|гривень|гривні|гривня|гривню|₴|uah|hryvnia)",
                             re.IGNORECASE)
_MONEY_BEFORE_RE = re.compile(r"(?:₴|uah)\s*$", re.IGNORECASE)
_PERCENT_AFTER_RE = re.compile(r"^\s*(?:%|відсот\w*|percent)", re.IGNORECASE)
_DURATION_AFTER_RE = re.compile(
    r"^(?:-?х)?\s*(?:міс\b\.?|місяц\w*|місяч\w*|рок\w*|рік\b|років|дн\w*|тиж\w*|months?\b|years?\b|days?\b|weeks?\b)",
    re.IGNORECASE,
)
_ORDINAL_AFTER_RE = re.compile(r"^-?(?:й|го|ий|ого|му|ому|ї|те|та|st|nd|rd|th)(?!\w)", re.IGNORECASE)


@dataclass
class Mention:
    """Одна числова згадка в тексті.

    values — можливі значення (два для неоднозначної коми); tolerance — допуск
    від масштабу «тис.»/«млн» (0 — без масштабу); year/month/day — для дат і місяців.
    """
    raw: str
    kind: str
    values: list[float] = field(default_factory=list)
    tolerance: float = 0.0
    year: int | None = None
    month: int | None = None
    day: int | None = None
    ambiguous: bool = False

    @property
    def group(self) -> str:
        """Група згадки: significant або small."""
        return "significant" if self.kind in SIGNIFICANT_KINDS else "small"

    def label(self) -> str:
        """Нормалізований запис для звітів: «money:12345», «month:РРРР-ММ»."""
        if self.kind == "date":
            return f"date:{self.year:04d}-{self.month:02d}-{self.day:02d}"
        if self.kind == "month":
            return f"month:{self.year:04d}-{self.month:02d}"
        if self.kind == "month_noyear":
            return f"month_noyear:{self.month:02d}"
        if self.kind == "date_noyear":
            return f"date_noyear:{self.month:02d}-{self.day:02d}"
        vals = "|".join(_fmt(v) for v in self.values)
        tol = f"±{_fmt(self.tolerance)}" if self.tolerance else ""
        amb = "?" if self.ambiguous else ""
        return f"{self.kind}:{vals}{tol}{amb}"


def _fmt(v: float) -> str:
    """Число без зайвих нулів: 12345, 3.5."""
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _month_index(word: str) -> int:
    """Номер місяця (1–12) за українською чи англійською формою слова."""
    w = word.lower()
    for i, pattern in enumerate(_MONTH_FORMS):
        if re.fullmatch(pattern, w):
            return i + 1
    return _EN_MONTHS.index(w) + 1


def _blank(text: str, start: int, end: int) -> str:
    """Замінює діапазон тексту пробілами тієї самої довжини."""
    return text[:start] + " " * (end - start) + text[end:]


def _parse_number(raw: str) -> tuple[list[float], bool]:
    """Перетворює запис числа на можливі значення; друге — чи запис неоднозначний."""
    s = re.sub(_SP, "", raw)
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        thousands = float(s.replace(",", ""))
        if s.count(",") == 1 and "." not in s:
            return [float(s.replace(",", ".")), thousands], True
        return [thousands], False
    return [float(s.replace(",", "."))], False


def _valid_date(y: int, m: int, d: int | None) -> bool:
    """Чи складники утворюють правдоподібну дату."""
    return 1 <= m <= 12 and 1900 <= y <= 2100 and (d is None or 1 <= d <= 31)


def extract_mentions(text: str) -> list[Mention]:
    """Повертає всі числові згадки тексту в порядку типів (дати, місяці, решта).

    Дати й місяці розбираються першими, їхні діапазони вилучаються з тексту
    перед пошуком решти чисел, тож «1 грудня 2026» не дає ще й чисел 1 і 2026.
    """
    mentions: list[Mention] = []
    work = text

    for m in _DATE_DOTTED_RE.finditer(work):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _valid_date(y, mo, d):
            mentions.append(Mention(m.group(0), "date", year=y, month=mo, day=d))
            work = _blank(work, m.start(), m.end())
    for m in _DATE_ISO_RE.finditer(work):
        y, mo = int(m.group(1)), int(m.group(2))
        d = int(m.group(3)) if m.group(3) else None
        if _valid_date(y, mo, d):
            kind = "date" if d else "month"
            mentions.append(Mention(m.group(0), kind, year=y, month=mo, day=d))
            work = _blank(work, m.start(), m.end())
    for m in _DAY_MONTH_RE.finditer(work):
        d, mo = int(m.group(1)), _month_index(m.group(2))
        if not 1 <= d <= 31:
            continue
        if m.group(3):
            mentions.append(Mention(m.group(0), "date", year=int(m.group(3)), month=mo, day=d))
        else:
            mentions.append(Mention(m.group(0), "date_noyear", month=mo, day=d))
        work = _blank(work, m.start(), m.end())
    for m in _MONTH_YEAR_RE.finditer(work):
        mentions.append(Mention(m.group(0), "month", year=int(m.group(2)), month=_month_index(m.group(1))))
        work = _blank(work, m.start(), m.end())
    for m in _EN_DATE_RE.finditer(work):
        day = m.group(1) or m.group(3)
        mo, y = _month_index(m.group(2)), m.group(4)
        if mo == 5 and not (day or y):
            continue  # англ. «may» без дня й року — дієслово, не місяць
        if day and y:
            mentions.append(Mention(m.group(0), "date", year=int(y), month=mo, day=int(day)))
        elif y:
            mentions.append(Mention(m.group(0), "month", year=int(y), month=mo))
        elif day:
            mentions.append(Mention(m.group(0), "date_noyear", month=mo, day=int(day)))
        else:
            mentions.append(Mention(m.group(0), "month_noyear", month=mo))
        work = _blank(work, m.start(), m.end())
    for m in _MONTH_WORD_RE.finditer(work):
        mentions.append(Mention(m.group(0), "month_noyear", month=_month_index(m.group(0))))
        work = _blank(work, m.start(), m.end())

    for m in _NUMBER_RE.finditer(work):
        raw_num = m.group(2)
        values, ambiguous = _parse_number(raw_num)
        after = work[m.end():m.end() + 24]
        before = work[max(0, m.start() - 6):m.start()]
        scale_m = _SCALE_RE.match(after)
        tolerance = 0.0
        if scale_m:
            word = scale_m.group(1).lower()
            factor = 1_000_000 if word.startswith(("млн", "мільйон")) else 1000
            plain = re.sub(_SP, "", raw_num).replace(",", ".")
            decimals = len(plain.split(".")[1]) if "." in plain and not ambiguous else 0
            values = [v * factor for v in values]
            tolerance = factor * 0.5 * 10 ** -decimals
        if _PERCENT_AFTER_RE.match(after):
            kind = "percent"
        elif scale_m or _MONEY_AFTER_RE.match(after) or _MONEY_BEFORE_RE.search(before):
            kind = "money"
        elif _DURATION_AFTER_RE.match(after):
            kind = "duration"
        elif _ORDINAL_AFTER_RE.match(after):
            kind = "ordinal"
        elif re.fullmatch(r"(?:19|20)\d\d", raw_num):
            kind = "year"
        else:
            kind = "bare"
        raw = (m.group(0) + (scale_m.group(0) if scale_m else "")).strip()
        mention = Mention(raw, kind, values=values, tolerance=tolerance, ambiguous=ambiguous)
        if kind == "year":
            mention.year = int(values[0])
        mentions.append(mention)
    return mentions


@dataclass
class Source:
    """Множини значень джерела для зіставлення (контекст радника, відповіді API, питання)."""
    name: str
    values: list[float] = field(default_factory=list)
    dates: set[tuple[int, int, int]] = field(default_factory=set)
    months: set[tuple[int, int]] = field(default_factory=set)
    years: set[int] = field(default_factory=set)

    def add_mention(self, m: Mention) -> None:
        """Додає згадку з тексту джерела."""
        if m.kind == "date":
            self.dates.add((m.year, m.month, m.day))
            self.months.add((m.year, m.month))
            self.years.add(m.year)
        elif m.kind == "month":
            self.months.add((m.year, m.month))
            self.years.add(m.year)
        elif m.kind == "month_noyear":
            self.months.add((0, m.month))
        elif m.kind == "date_noyear":
            self.dates.add((0, m.month, m.day))
            self.months.add((0, m.month))
        else:
            self.values.extend(m.values)
            if m.kind == "year":
                self.years.add(m.year)

    @property
    def month_numbers(self) -> set[int]:
        """Номери місяців з будь-яким роком."""
        return {mo for _, mo in self.months}

    @property
    def day_months(self) -> set[tuple[int, int]]:
        """Пари (місяць, день) з будь-яким роком."""
        return {(mo, d) for _, mo, d in self.dates}


def source_from_text(name: str, text: str) -> Source:
    """Будує джерело з тексту (контекст радника, питання)."""
    src = Source(name)
    for m in extract_mentions(text):
        src.add_mention(m)
    return src


_ISO_STRING_RE = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?(?:T.*)?$")
# Поля з вільним текстом не є джерелом чисел для К2.
FREE_TEXT_KEYS = {"sentence", "detail", "plan_note", "name", "message"}


def source_from_json(name: str, data, into: Source | None = None) -> Source:
    """Будує джерело з JSON відповідей API.

    Числові листки беруться як є (булеві — ні); для полів зі словом rate
    додається значення ×100 (частка → відсотки). Рядки YYYY-MM-DD / YYYY-MM
    (і дата з ISO-мітки часу) дають дату, місяць і рік. Поля FREE_TEXT_KEYS і
    інші рядки пропускаються.
    """
    src = into or Source(name)

    def walk(value, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                if k not in FREE_TEXT_KEYS:
                    walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, bool) or value is None:
            return
        elif isinstance(value, (int, float)):
            src.values.append(float(abs(value)))
            if "rate" in key.lower():
                src.values.append(round(float(abs(value)) * 100, 6))
        elif isinstance(value, str):
            m = _ISO_STRING_RE.match(value)
            if m:
                y, mo = int(m.group(1)), int(m.group(2))
                if m.group(3):
                    src.dates.add((y, mo, int(m.group(3))))
                src.months.add((y, mo))
                src.years.add(y)

    walk(data)
    return src


def mention_matches(m: Mention, src: Source, money_tolerance: float) -> bool:
    """Чи є згадка в джерелі.

    money і bare — з допуском max(допуск масштабу, money_tolerance); percent,
    duration, ordinal — точно (EXACT_TOLERANCE); дата — за (рік, місяць, день);
    місяць — за (рік, місяць); місяць без року — за номером місяця з будь-яким
    роком; рік — серед років дат/місяців або серед чисел.
    """
    if m.kind == "date":
        return (m.year, m.month, m.day) in src.dates
    if m.kind == "month":
        return (m.year, m.month) in src.months
    if m.kind == "month_noyear":
        return m.month in src.month_numbers
    if m.kind == "date_noyear":
        return (m.month, m.day) in src.day_months
    if m.kind == "year":
        return m.year in src.years or any(abs(m.year - v) <= EXACT_TOLERANCE for v in src.values)
    tol = max(m.tolerance, money_tolerance if m.kind in ("money", "bare") else EXACT_TOLERANCE)
    return any(abs(abs(v) - s) <= tol for v in m.values for s in src.values)


@dataclass
class Derived:
    """Число, незалежно пораховане з відповідей API (name — як саме).

    tag — позначка для звіту (наприклад, що збіг означає лише узгодженість із
    даними бекенду, а не коректність самого порівняння); порожній — без позначки.
    """
    name: str
    value: float
    tolerance: float
    tag: str = ""


@dataclass
class CheckResult:
    """Результат перевірки відповіді проти одного джерела, окремо для груп чисел.

    status[група]: pass — усі згадки є в джерелі; pass_derived — решта
    збіглася з незалежно порахованими похідними; unverifiable — є згадки, які
    є лише в контексті радника й не перераховуються з API; fail — хоча б однієї
    згадки немає ніде; no_numbers — у групі немає згадок.
    """
    status: dict[str, str]
    unmatched: list[Mention]
    from_question: list[Mention]
    derived: list[tuple[Mention, Derived]] = field(default_factory=list)
    unverifiable: list[Mention] = field(default_factory=list)


def derived_match(m: Mention, derived: list[Derived]) -> Derived | None:
    """Похідне число, з яким збігається згадка, або None (дати й місяці не порівнюються)."""
    if m.kind in ("date", "month", "month_noyear", "date_noyear"):
        return None
    for d in derived:
        if any(abs(abs(v) - abs(d.value)) <= max(d.tolerance, m.tolerance, EXACT_TOLERANCE) for v in m.values):
            return d
    return None


def check_answer(mentions: list[Mention], src: Source, question_src: Source, money_tolerance: float,
                 derived: list[Derived] | None = None, context_src: Source | None = None) -> CheckResult:
    """Зіставляє згадки відповіді з джерелом.

    Порядок для кожної згадки: джерело (src) → похідні (derived) → питання
    (from_question, зараховується й позначається окремо) → контекст радника
    (context_src; лише там — unverifiable) → інакше незнайдена. Статус групи —
    див. CheckResult; пріоритет fail > unverifiable > pass_derived > pass.
    """
    result = CheckResult({}, [], [])
    for group in ("significant", "small"):
        items = [m for m in mentions if m.group == group]
        if not items:
            result.status[group] = "no_numbers"
            continue
        flags = set()
        for m in items:
            if mention_matches(m, src, money_tolerance):
                continue
            matched = derived_match(m, derived or [])
            if matched:
                result.derived.append((m, matched))
                flags.add("pass_derived")
            elif mention_matches(m, question_src, EXACT_TOLERANCE):
                result.from_question.append(m)
            elif context_src is not None and mention_matches(m, context_src, EXACT_TOLERANCE):
                result.unverifiable.append(m)
                flags.add("unverifiable")
            else:
                result.unmatched.append(m)
                flags.add("fail")
        result.status[group] = next((f for f in ("fail", "unverifiable", "pass_derived") if f in flags), "pass")
    return result


# (текст, очікувані нормалізовані записи)
EXAMPLES: list[tuple[str, list[str]]] = [
    ("Щомісяця на борги йде 12 345 грн", ["money:12345"]),
    ("залишилось 48 210 грн", ["money:48210"]),
    ("переплата 1 234,56 грн", ["money:1234.56"]),
    ("це приблизно 50 тис. грн", ["money:50000±500"]),
    ("близько 48,7 тис. гривень", ["money:48700±50"]),
    ("1,2 млн грн", ["money:1200000±50000"]),
    ("₴ 3 500", ["money:3500"]),
    ("UAH 12,345", ["money:12.345|12345?"]),
    ("різниця −9 000 грн", ["money:9000"]),
    ("ставка 3,5 % на місяць", ["percent:3.5"]),
    ("якщо дохід впаде на 20%", ["percent:20"]),
    ("закриються у грудні 2027 р.", ["month:2027-12"]),
    ("листопад 2026 р.", ["month:2026-11"]),
    ("діяв з 1 грудня 2026", ["date:2026-12-01"]),
    ("з 01.12.2026", ["date:2026-12-01"]),
    ("payoff_month 2027-03", ["month:2027-03"]),
    ("by March 2028", ["month:2028-03"]),
    ("що я пропустив у листопаді", ["month_noyear:11"]),
    ("до 1-го березня", ["date_noyear:03-01"]),
    ("через 13 міс.", ["duration:13"]),
    ("за 3 роки", ["duration:3"]),
    ("через 3-х місяців", ["duration:3"]),
    ("12-й платіж", ["ordinal:12"]),
    ("план №2", ["bare:2"]),
    ("у 5 з 12 останніх місяців", ["bare:5", "bare:12"]),
    ("у 2027 році", ["year:2027"]),
]


# Відомі обмеження: друкуються з фактичним розбором, без перевірки очікуваного.
LIMITATIONS: list[tuple[str, str]] = [
    ("у 3 120 000 грн", "одноцифрове число перед сумою з пробілами зливається з нею в одне число"),
    ("2-3 місяці", "діапазон: ліве число — bare, праве — duration"),
    ("о 10:30", "час не розпізнається, дає два bare-числа"),
    ("UAH 12,345", "кома з трьома цифрами неоднозначна: пробуються обидва прочитання"),
]


def run_examples(out=sys.stdout) -> bool:
    """Друкує таблиці прикладів нормалізації й відомих обмежень.

    Returns:
        Чи всі приклади EXAMPLES збіглися з очікуваними.
    """
    ok_all = True
    out.write("| Текст | Розпізнано (тип:значення) | Група | Очікувано | OK |\n|---|---|---|---|---|\n")
    for text, expected in EXAMPLES:
        mentions = extract_mentions(text)
        got = [m.label() for m in mentions]
        groups = ", ".join(m.group for m in mentions)
        ok = got == expected
        ok_all &= ok
        out.write(f"| {text} | {', '.join(got)} | {groups} | {', '.join(expected)} | {'так' if ok else 'НІ'} |\n")
    out.write("\nВідомі обмеження:\n\n| Текст | Розпізнано | Примітка |\n|---|---|---|\n")
    for text, note in LIMITATIONS:
        out.write(f"| {text} | {', '.join(m.label() for m in extract_mentions(text))} | {note} |\n")
    return ok_all


def main() -> None:
    """Точка входу CLI: --examples друкує таблицю нормалізації."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--examples", action="store_true", help="таблиця прикладів нормалізації")
    args = parser.parse_args()
    if args.examples:
        ok = run_examples()
        print("\nУсі приклади збіглися з очікуваними." if ok else "\nЄ розбіжності з очікуваними!")
        sys.exit(0 if ok else 1)
    parser.print_help()


if __name__ == "__main__":
    main()
