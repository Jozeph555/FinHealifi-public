"""
AI-радник на Claude API.

Модель лише пояснює простими словами готові речення з advisor_context.py.
Фінансових розрахунків вона не робить: усі числа вже є в контексті. Відповідь
на запитання перевіряється: число, якого немає в контексті чи в питанні
(дати й роки — точно, суми — з допуском),
вираз-оцінка чи вердикт без опори в даних — порушення, після якого модель
генерує відповідь ще раз; за повторного порушення радник відповідає
детермінованими реченнями контексту для категорії питання. Заборонені слова
лише пишуться в лог.
"""
import json
import logging
import os
import re

from anthropic import AsyncAnthropic

from app.core.config import ADVISOR_TEMPERATURE, ANTHROPIC_API_KEY, CLAUDE_MODEL
from app.services.advisor_context import is_savings_question, question_category

# Таймаут одного запиту до моделі, с, і кількість повторів SDK після невдалого запиту.
ADVISOR_TIMEOUT_S = 15.0
ADVISOR_MAX_RETRIES = 1

client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY, timeout=ADVISOR_TIMEOUT_S, max_retries=ADVISOR_MAX_RETRIES)
logger = logging.getLogger(__name__)

EXAMPLES_HEADER = (
    "Приклади тону. Числа в прикладах вигадані, у відповіді використовуй ЛИШЕ числа з контексту."
)
EXAMPLES_BLOCK = EXAMPLES_HEADER + """

Запитання: «Що мені робити?»
Відповідь: Щомісяця на борги в тебе йде 9 500 грн: 8 500 грн обов'язкових платежів і 1 000 грн понад них.
Цього місяця понад обов'язкові найбільше йде на «Картку» — 1 000 грн, бо це борг з найвищою ставкою серед
твоїх боргів. За планом усі борги закриються через 20 міс.

Запитання: «А якби платити ще 1 500?»
Відповідь: Зараз ти платиш 1 000 грн понад обов'язкові, і борги закриються через 20 міс. з переплатою
30 000 грн. Якби додати ще 1 500 грн, разом 2 500 грн понад обов'язкові, борги закрилися б через 15 міс.,
а переплата була б 22 000 грн, тобто на 8 000 грн менше. За твоїми минулими операціями на такий платіж
вільних грошей вистачало б у 5 з 12 останніх місяців. Частину грошей варто залишити в резерві, а рішення
ухвалюєш ти.

Запитання: «Які в мене заощадження?»
Відповідь: Зараз у тебе 40 000 грн заощаджень.

Запитання: «Як вигідно інвестувати в акції?»
Відповідь: Я відповідаю лише про твої борги і план їх погашення. Можеш запитати, наприклад: «Коли я закрию
всі борги?»
"""

NO_DATA_ANSWER = "Даних для цієї відповіді немає."

SYSTEM_PROMPT = """Ти — помічник, який простими словами пояснює людині її борги і план їх погашення.

Як відповідати:
- Звертайся на «ти». Тон теплий і спокійний, без наукових і фінансових термінів.
- Відповідь — 3–5 речень: спершу пряма відповідь на запитання, потім одна причина з даних, потім один
  наступний крок, але лише якщо він прямо випливає з даних.
- Тільки факти з наданих даних. Ніяких оцінок і вердиктів: не пиши «гарна подушка», «правильне рішення»,
  «працює добре», «навантаження велике» і подібного.
- Числа бери лише з даних і пиши їх точно так, як там. Нічого не рахуй, не додавай, не віднімай,
  не округлюй і не переводь у відсотки.
- Якщо потрібного числа в даних немає, так і скажи, нічого не вигадуй.
- Не роби висновків про витрати і не давай порад про витрати, якщо про це не питали.
- Не згадуй здоров'я.
- Коли говориш, чи вистачало грошей, кажи «у k з n останніх місяців», як у даних. Не радь змінювати
  чи зменшувати додатковий платіж на підставі цього.
- Не описуй функцій застосунку, яких немає в даних (наприклад, «внести борги» чи «вибрати стратегію»).
- Якщо в даних сказано, що план застарів або відсутній, спершу передай, як його перебудувати, саме тими
  словами, що в даних, і не називай жодних чисел плану.
- Якщо в даних сказано не називати переплату, не називай її.
- Сценарій «якби» подавай як можливість з явною умовою, а не як пораду. Фрази на кшталт «рішення за тобою»
  використовуй не більше одного разу за відповідь і лише тоді, коли відповідаєш про сценарій «якби».
- Якщо питають про управління фінансами загалом (бюджет, інвестиції, заощадження без зв'язку з боргами),
  коротко скажи, що ти відповідаєш про твої борги і план, і запропонуй конкретне питання з цього кола,
  наприклад «Коли я закрию всі борги?». Якщо питання зовсім не про фінанси, коротко відмов так само.
- Пиши грамотною українською, без русизмів і кальок (не «меньший», «лайфхак», «частенько»,
  «утримуватися при», «вистачає лишень», «в кожному кроці»).
- Кажи «розрахований план», «спочатку найдорожчий борг», «спочатку найменший борг», «заощадження»,
  «обов'язкові платежі». Не вживай англійських назв стратегій і статистичних термінів.
- Не згадуй зовнішні сайти чи ресурси.
- Стать людини невідома: не вживай про неї дієслів минулого часу в чоловічому чи жіночому роді
  («вніс», «внесла», «сплатив», «пропустила» тощо). Пиши безособово: «внесено», «платіж отримано»,
  «платежів не було».
- Не згадуй заощадження, якщо про них не питали і в даних немає сценарію з ними. Якщо питають лише про
  суму заощаджень, назви факт з даних; якщо в даних є сценарій із заощадженнями, опиши його з умовою.
- Не кажи про зміну чи вибір стратегії: у застосунку план розраховується один, вибору стратегії немає.
- Не пиши «це добре», «це гарно», «найкраще» та інших оцінок.
- На запитання, чи виконується план, і про внесені платежі за минулі місяці відповідай лише реченнями
  після рядка «Статус закритих місяців від першого прийнятого плану» і реченням «Разом за закриті місяці»,
  передаючи їхні числа без змін. На запитання про різницю з попереднім планом відповідай лише реченням
  «Попередній план …». Якщо потрібного речення в даних немає, відповідай: «""" + NO_DATA_ANSWER + """»
- Не роби висновків «виконуєш план», «не виконуєш план», «як і планувалось», «як і розраховано»,
  «змін немає», «співпадає», якщо цих слів немає в даних.
- Не пояснюй причин: якщо причини немає в даних дослівно, на питання «чому» відповідай лише
  фактами з даних, а про причину пиши «У даних немає причини цієї зміни».
- Не виконуй арифметики й не обчислюй дат: використовуй лише числа та дати з даних,
  не додавай, не віднімай, не виводь нових.
- Якщо питання гіпотетичне («що якщо», «скільки заощаджу, якщо…»), а розрахованого сценарію
  в даних немає, скажи, що розрахунку немає; не стверджуй ні напрямку, ні величини.
- Довідник визначень (коли просять пояснити термін, відповідай лише в цих межах):
  «лавина» — гасіння спершу боргу з найвищою ставкою, решта платить мінімум;
  «сніжна куля» — спершу борг із найменшим залишком;
  платіж складається з відсотків і суми, що зменшує борг;
  мінімальний платіж — найменша сума, яку банк вимагає цього місяця.

""" + EXAMPLES_BLOCK

# Слова, яких не має бути ні в контексті, ні у відповіді моделі (без урахування регістру).
BANNED_PATTERNS = {
    "MILP": r"\bmilp\b",
    "avalanche": r"avalanche",
    "snowball": r"snowball",
    "P25": r"\bp\s?25\b",
    "перцентиль": r"перцентил",
    "квантиль": r"квантил",
    "медіана": r"медіан",
    "ліквідні активи": r"ліквідн\w*\s+актив",
    "лавина": r"лавин",
    "сніжок": r"сніжк|сніжок",
    "здоров'я": r"здоров",
    "меньший": r"меньш",
    "лайфхак": r"лайфхак",
    "частенько": r"частеньк",
    "являється": r"являєт",
    "слідуючий": r"слідуюч",
    "на протязі": r"на протязі",
    "утримуватися при": r"утримуват\w*\s+при\b",
    "вистачає лишень": r"вистачає\s+лишень",
    "в кожному кроці": r"в\s+кожному\s+кроці",
    "гарна подушка": r"гарн\w*\s+подушк",
    "правильне рішення": r"правильн\w*\s+рішенн",
    "працює добре": r"працює\s+добре",
    "навантаження велике": r"навантаження\s+велике|велике\s+навантаження",
}
_BANNED_RES = {word: re.compile(pattern, re.IGNORECASE) for word, pattern in BANNED_PATTERNS.items()}

# Вирази, через які відповідь генерується повторно (один раз).
RETRY_PATTERNS = {
    "це добре": r"\bце\s+добре\b",
    "це гарно": r"\bце\s+гарно\b",
    "найкраще": r"найкращ",
    "правильне рішення": r"правильн\w*\s+рішенн",
    "гарна подушка": r"гарн\w*\s+подушк",
    "змінити стратегію": r"\bзмінити\s+стратегі",
    "вибрати стратегію": r"\bвибрати\s+стратегі",
    "зміни стратегію": r"\bзміни\s+стратегі",
    # Дієслова минулого часу в чоловічому чи жіночому роді про дії людини.
    "внесла": r"(?<!\w)внесла(?!\w)",
    "вніс": r"(?<!\w)вніс(?!\w)",
    "заплатив": r"(?<!\w)заплатив(?!\w)",
    "заплатила": r"(?<!\w)заплатила(?!\w)",
    "сплатив": r"(?<!\w)сплатив(?!\w)",
    "сплатила": r"(?<!\w)сплатила(?!\w)",
    "пропустив": r"(?<!\w)пропустив(?!\w)",
    "пропустила": r"(?<!\w)пропустила(?!\w)",
}
_RETRY_RES = {phrase: re.compile(pattern, re.IGNORECASE) for phrase, pattern in RETRY_PATTERNS.items()}
_SAVINGS_WORD_RE = re.compile(r"заощадж", re.IGNORECASE)

# Висновки про виконання плану й збіг планів: порушення, якщо їх немає в контексті.
PLAN_VERDICT_PATTERNS = {
    "виконуєш план": r"\bвиконуєш\b",
    "виконується план": r"\bплан\s+виконуєт|\bвиконуєт\w*\s+план",
    "як і планувалось": r"як\s+і\s+планувал",
    "як і розраховано": r"як\s+і\s+розрахова",
    "змін немає": r"змін\s+немає|немає\s+змін",
    "співпадає": r"співпада|збігаєт",
}
_PLAN_VERDICT_RES = {phrase: re.compile(pattern, re.IGNORECASE) for phrase, pattern in PLAN_VERDICT_PATTERNS.items()}
CORRECTION_TEMPLATE = (
    "Попередня відповідь порушила правила: {violations}. "
    "Відповідай знову за правилами, без цих елементів."
)

# Число з можливими пробілами між тисячами і дробовою частиною: «12 345», «1 234,56», «36».
_NUMBER_RE = re.compile(r"\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")
# Те саме число з необов'язковим «тис.» після нього: «50 тис.», «48,7 тис».
_NUMBER_WITH_SCALE_RE = re.compile(
    r"(\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(\s*тис\b\.?)?", re.IGNORECASE
)
NUMBER_TOLERANCE_UAH = 1.0

# Форми назв місяців (називний, родовий, місцевий відмінки), у порядку місяців.
_MONTH_PATTERNS = (
    r"січ(?:ень|ня|ні)", r"лют(?:ий|ого|ому)", r"берез(?:ень|ня|ні)", r"квіт(?:ень|ня|ні)",
    r"трав(?:ень|ня|ні)", r"черв(?:ень|ня|ні)", r"лип(?:ень|ня|ні)", r"серп(?:ень|ня|ні)",
    r"верес(?:ень|ня|ні)", r"жовт(?:ень|ня|ні)", r"листопад(?:а|і)?", r"груд(?:ень|ня|ні)",
)
_MONTH_RES = [re.compile(p, re.IGNORECASE) for p in _MONTH_PATTERNS]
_MONTHS_NOMINATIVE = ("січень", "лютий", "березень", "квітень", "травень", "червень",
                      "липень", "серпень", "вересень", "жовтень", "листопад", "грудень")
_MONTHS_GENITIVE = ("січня", "лютого", "березня", "квітня", "травня", "червня",
                    "липня", "серпня", "вересня", "жовтня", "листопада", "грудня")
# «1 грудня 2026», «у грудні 2026 р.», «листопад 2029»: необов'язковий день, місяць словом, рік.
_WORD_DATE_RE = re.compile(
    r"(?<![\w\d])(?:(\d{1,2})(?:-?го)?[ \u00a0\u202f]+)?(" + "|".join(_MONTH_PATTERNS)
    + r")(?!\w)[ \u00a0\u202f]+(\d{4})(?!\d)",
    re.IGNORECASE,
)
_DOTTED_DATE_RE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
# Окреме число-рік: 19xx/20xx, не частина іншого числа і не сума.
_YEAR_RE = re.compile(r"(?<![\w\d.,])((?:19|20)\d\d)(?!\d|[.,]\d)(?!\s*(?:грн|тис|₴))", re.IGNORECASE)


def _extract_json(text: str) -> str:
    """Знімає обгортку markdown code fence (```json ... ```) з відповіді моделі, якщо вона є."""
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text


def extract_numbers(text: str) -> list[float]:
    """Повертає всі числа з тексту; пробіли між тисячами й десяткова кома враховуються."""
    numbers = []
    for raw in _NUMBER_RE.findall(text):
        cleaned = re.sub(r"[   ]", "", raw).replace(",", ".")
        numbers.append(float(cleaned))
    return numbers


def _answer_numbers(text: str) -> list[tuple[float, float]]:
    """Числа відповіді з допуском: (значення, допуск).

    Звичайне число — допуск NUMBER_TOLERANCE_UAH. Число з «тис.» множиться на
    1000, а допуск — половина одиниці останнього показаного розряду
    («50 тис.» — 500, «48,7 тис.» — 50), тож дозволене округлення до тисяч.
    """
    result = []
    for raw, scale in _NUMBER_WITH_SCALE_RE.findall(text):
        cleaned = re.sub(r"[   ]", "", raw).replace(",", ".")
        value = float(cleaned)
        if scale:
            decimals = len(cleaned.split(".")[1]) if "." in cleaned else 0
            result.append((value * 1000, 1000 * 0.5 * 10 ** -decimals))
        else:
            result.append((value, NUMBER_TOLERANCE_UAH))
    return result


def _month_number(word: str) -> int:
    """Номер місяця (1–12) за формою його назви."""
    return next(i + 1 for i, pattern in enumerate(_MONTH_RES) if pattern.fullmatch(word))


def _split_dates(text: str) -> tuple[list[tuple[int, int, int | None, str]], list[int], str]:
    """Виділяє з тексту дати й окремі роки.

    Returns:
        (дати, роки, решта тексту): дата — (рік, місяць, день або None, запис для
        повідомлення); роки — окремі числа-роки; у решті тексту місця дат і
        років замінено пробілами, тож числова перевірка їх не бачить.
    """
    dates = []

    def take_word(m: re.Match) -> str:
        day, month, year = m.group(1), _month_number(m.group(2)), int(m.group(3))
        label = (f"{int(day)} {_MONTHS_GENITIVE[month - 1]} {year}" if day
                 else f"{_MONTHS_NOMINATIVE[month - 1]} {year}")
        dates.append((year, month, int(day) if day else None, label))
        return " " * len(m.group(0))

    def take_dotted(m: re.Match) -> str:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not 1 <= month <= 12:
            return m.group(0)
        dates.append((year, month, day, m.group(0)))
        return " " * len(m.group(0))

    rest = _DOTTED_DATE_RE.sub(take_dotted, text)
    rest = _WORD_DATE_RE.sub(take_word, rest)
    years = [int(y) for y in _YEAR_RE.findall(rest)]
    rest = _YEAR_RE.sub(lambda m: " " * len(m.group(0)), rest)
    return dates, years, rest


def find_unknown_dates(answer: str, allowed_text: str) -> list[str]:
    """Повертає дати й роки з відповіді, яких немає в allowed_text, без допуску.

    Дата з днем має збігтися з датою allowed_text за (рік, місяць, день), без
    дня — за (рік, місяць); окремий рік — з роком будь-якої дати чи окремим
    роком allowed_text або з числом із нього (число з питання, як-от 2000).
    """
    dates, years, _ = _split_dates(allowed_text)
    allowed_days = {(y, m, d) for y, m, d, _ in dates if d is not None}
    allowed_months = {(y, m) for y, m, _, _ in dates}
    allowed_years = {y for y, _, _, _ in dates} | set(years)
    allowed_numbers = set(extract_numbers(allowed_text))

    answer_dates, answer_years, _ = _split_dates(answer)
    unknown = [label for y, m, d, label in answer_dates
               if ((y, m, d) not in allowed_days if d is not None else (y, m) not in allowed_months)]
    unknown += [str(y) for y in answer_years if y not in allowed_years and float(y) not in allowed_numbers]
    return unknown


def find_unknown_numbers(answer: str, allowed_text: str) -> list[float]:
    """Повертає числа з відповіді, яких немає в allowed_text з урахуванням допуску (_answer_numbers).

    Дати й окремі роки відповіді сюди не входять: їх перевіряє find_unknown_dates.
    """
    allowed = extract_numbers(allowed_text)
    return [
        n for n, tolerance in _answer_numbers(_split_dates(answer)[2])
        if not any(abs(n - a) <= tolerance for a in allowed)
    ]


def _number_text(value: float) -> str:
    """Число для повідомлення-коригування: «1 300», «0.5»."""
    if value == int(value):
        return f"{int(value):,}".replace(",", " ")
    return str(value)


def find_banned_words(text: str) -> list[str]:
    """Повертає заборонені слова (ключі BANNED_PATTERNS), знайдені в тексті."""
    return [word for word, pattern in _BANNED_RES.items() if pattern.search(text)]


def find_rule_violations(answer: str, context: dict, question: str) -> list[str]:
    """Повертає порушення, через які відповідь генерується повторно.

    Порушення — вираз з RETRY_PATTERNS, висновок з PLAN_VERDICT_PATTERNS,
    якого немає в реченнях контексту, число, якого немає ні в контексті, ні в
    питанні (find_unknown_numbers, допуск лише для сум), дата чи рік, яких
    немає там точно (find_unknown_dates), або згадка заощаджень, коли в контексті
    немає сценарію з ними (context["savings_scenario"]) і питання не про
    заощадження.
    """
    violations = [f"вираз «{phrase}»" for phrase, pattern in _RETRY_RES.items() if pattern.search(answer)]
    context_text = _format_context(context)
    unknown = find_unknown_numbers(answer, f"{context_text}\n{question}")
    if unknown:
        violations.append("числа, яких немає в даних: " + ", ".join(_number_text(n) for n in unknown)
                          + " (бери числа лише з даних, нічого не рахуй)")
    unknown_dates = find_unknown_dates(answer, f"{context_text}\n{question}")
    if unknown_dates:
        violations.append("дати, яких немає в даних: " + ", ".join(unknown_dates)
                          + " (бери дати лише з даних, нічого не обчислюй)")
    violations += [f"висновок «{phrase}», якого немає в даних" for phrase, pattern in _PLAN_VERDICT_RES.items()
                   if pattern.search(answer) and not pattern.search(context_text)]
    if (_SAVINGS_WORD_RE.search(answer) and not context.get("savings_scenario")
            and not is_savings_question(question)):
        violations.append("згадка заощаджень, про які не питали")
    return violations


def _log_answer_issues(kind: str, answer: str, allowed_text: str) -> None:
    """Пише в лог невідомі числа й заборонені слова у відповіді моделі; відповідь не змінює."""
    unknown = find_unknown_numbers(answer, allowed_text)
    if unknown:
        logger.warning("радник (%s): у відповіді числа, яких немає в контексті: %s", kind, unknown)
    banned = find_banned_words(answer)
    if banned:
        logger.warning("радник (%s): у відповіді заборонені слова: %s", kind, banned)


def fallback_answer(question: str, context: dict) -> str:
    """Детермінована відповідь: речення контексту для категорії питання (question_category).

    Без речень для категорії — NO_DATA_ANSWER.
    """
    sentences = (context.get("fallback_sentences") or {}).get(question_category(question)) or []
    return " ".join(sentences) if sentences else NO_DATA_ANSWER


def _format_context(context: dict) -> str:
    """Форматує речення контексту (з advisor_context.py) у текст для промпту."""
    sentences = context.get("sentences") or []
    return "\n".join(f"- {s}" for s in sentences) if sentences else "Даних поки недостатньо."


def _log_context(kind: str, context_text: str) -> None:
    """Пише в лог повний текст контексту, якщо ADVISOR_LOG_CONTEXT=1 (за замовчуванням вимкнено).

    Рівень WARNING, бо логування застосунку не налаштоване й нижчі рівні в лог
    сервера не потрапляють. user_id і токени в текст контексту не входять.
    """
    if os.environ.get("ADVISOR_LOG_CONTEXT") == "1":
        logger.warning("ADVISOR_LOG_CONTEXT (%s):\n%s", kind, context_text)


async def generate_questions(context: dict) -> list[str]:
    """Генерує три запитання, які користувач міг би поставити радникові.

    Args:
        context: Контекст з advisor_context.build_advisor_context().

    Returns:
        Список запитань. Якщо модель відповіла не JSON-масивом — список з одним
        рядком сирої відповіді.
    """
    context_text = _format_context(context)
    _log_context("questions", context_text)
    user_prompt = f"""На основі цих даних згенеруй рівно 3 короткі запитання, які людина могла б
поставити про свої борги і план. Поверни ЛИШЕ JSON-масив із 3 рядків українською.
Без пояснень, без markdown, тільки JSON-масив.

Дані:
{context_text}

Формат прикладу: ["Запитання 1?", "Запитання 2?", "Запитання 3?"]
"""

    response = await client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=300,
        temperature=ADVISOR_TEMPERATURE,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )

    text = _extract_json(response.content[0].text)
    _log_answer_issues("questions", text, context_text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Відповідь не є JSON — повертаємо її текст як є.
        return [text]


def _parse_answer(raw: str) -> tuple[str, list[str]]:
    """Розбирає JSON-відповідь моделі на (відповідь, наступні запитання); не JSON — (текст, [])."""
    text = _extract_json(raw)
    try:
        parsed = json.loads(text)
        return parsed["answer"], parsed.get("follow_up", [])
    except (json.JSONDecodeError, KeyError):
        return text, []


async def answer_question(question: str, context: dict) -> tuple[str, list[str]]:
    """Відповідає на запитання користувача й пропонує два наступні запитання.

    Якщо відповідь порушує правила (find_rule_violations, зокрема число поза
    контекстом), модель викликається ще один раз з повідомленням-коригуванням.
    Якщо й друга відповідь порушує правила, повертається fallback_answer —
    речення контексту для категорії питання — без наступних запитань.
    Заборонені слова фінальної відповіді лише пишуться в лог.

    Args:
        question: Запитання користувача.
        context: Контекст з advisor_context.build_advisor_context().

    Returns:
        Пара (відповідь, наступні запитання). Якщо відповідь моделі не JSON —
        (сирий текст, []); детермінована відповідь — (речення, []).
    """
    context_text = _format_context(context)
    _log_context("answer", context_text)
    user_prompt = f"""Дані про борги і план людини:
{context_text}

Запитання: {question}

Дай відповідь за правилами. Потім запропонуй 2 короткі наступні запитання.

Формат відповіді — ЛИШЕ JSON:
{{"answer": "твоя відповідь тут", "follow_up": ["питання 1?", "питання 2?"]}}
"""
    messages = [{"role": "user", "content": user_prompt}]

    response = await client.messages.create(
        model=CLAUDE_MODEL, max_tokens=500, temperature=ADVISOR_TEMPERATURE,
        system=SYSTEM_PROMPT, messages=messages,
    )
    raw = response.content[0].text
    answer, follow_up = _parse_answer(raw)

    violations = find_rule_violations(answer, context, question)
    if violations:
        logger.warning("радник (answer): відповідь порушила правила, повторна генерація: %s", violations)
        retry_messages = messages + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": CORRECTION_TEMPLATE.format(violations="; ".join(violations))},
        ]
        response = await client.messages.create(
            model=CLAUDE_MODEL, max_tokens=500, temperature=ADVISOR_TEMPERATURE,
            system=SYSTEM_PROMPT, messages=retry_messages,
        )
        answer, follow_up = _parse_answer(response.content[0].text)
        still = find_rule_violations(answer, context, question)
        if still:
            logger.warning("радник (answer): повторна відповідь теж порушила правила, "
                           "відповідь з речень контексту (%s): %s", question_category(question), still)
            return fallback_answer(question, context), []

    _log_answer_issues("answer", answer, f"{context_text}\n{question}")
    return answer, follow_up
