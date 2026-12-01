"""
Нейтральні щодо статі форми в радника.

Детерміновані речення контексту (sentences і fallback_sentences у кількох
сценаріях, речення наслідку debt_outcome) і всі рядкові константи
advisor_context.py / debt_outcome.py не містять дієслів минулого часу про дії
людини в чоловічому чи жіночому роді (GENDERED_PAST_RE). Гендеровані форми
відповіді моделі — порушення (find_rule_violations), нейтральні — ні;
у SYSTEM_PROMPT є правило про невідому стать. Шаблони й основи записано лише
кирилицею. Claude API не викликається.
"""
import ast
import re
from datetime import date
from pathlib import Path

import pytest

import app.services.advisor_context as advisor_context_module
import app.services.debt_outcome as debt_outcome_module
from app.services.advisor_context import build_advisor_context
from app.services.debt_outcome import STATUS_OK, STATUS_PAID_OFF, outcome_sentence, unresolved_sentence
from app.services.llm_advisor import EXAMPLES_BLOCK, RETRY_PATTERNS, SYSTEM_PROMPT, find_rule_violations
from tests.test_advisor_month_status import (  # noqa: F401 — clock підхоплюється pytest як фікстура
    _accept,
    _debts,
    _two_versions_november_without_payments,
    clock,
)

# Основи дієслів дій людини; форма минулого часу ч./ж. роду — основа + «в» / «ла».
GENDERED_STEMS = (
    "внес", "сплати", "заплати", "пропусти", "плати", "зроби", "вказа", "прийня", "отрима",
    "дода", "позначи", "ввел", "закри", "погаси", "переказа", "відкла", "зароби",
)
# Неправильні форми чоловічого роду, що не утворюються як основа + «в».
GENDERED_IRREGULAR = ("вніс", "ввів")
GENDERED_PAST_RE = re.compile(
    r"(?<!\w)(?:" + "|".join(GENDERED_IRREGULAR) + r"|(?:" + "|".join(GENDERED_STEMS) + r")(?:в|ла))(?!\w)",
    re.IGNORECASE,
)
NEW_RETRY_FORMS = ("внесла", "вніс", "заплатив", "заплатила", "сплатив", "сплатила", "пропустив", "пропустила")
NEUTRAL_FORMS = ("внесено", "сплачено", "пропущено", "платіж отримано", "платежів не було", "внесені платежі")

_REGEX_SYNTAX_RE = re.compile(r"\\[A-Za-z]|\(\?[:<!=]+")


def _latin_letters(text: str) -> list[str]:
    """Латинські літери в тексті після вилучення синтаксису regex (\\w, \\s, (?:, (?<! …)."""
    return re.findall(r"[A-Za-z]", _REGEX_SYNTAX_RE.sub("", text))


def _gendered(text: str) -> list[str]:
    return [m.group(0) for m in GENDERED_PAST_RE.finditer(text)]


def _string_constants(module) -> list[str]:
    """Рядкові літерали модуля (зокрема частини f-рядків), крім докстрінгів і аргументів re.compile.

    Аргументи re.compile — шаблони розпізнавання питання користувача, у відповідь вони не потрапляють.
    """
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    skipped = {id(n.body[0].value) for n in ast.walk(tree)
               if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
               and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for call in ast.walk(tree):
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "compile"
                and call.args):
            skipped |= {id(n) for n in ast.walk(call.args[0])}
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skipped]


def _all_context_text(context: dict) -> str:
    fallback = context.get("fallback_sentences") or {}
    return "\n".join([*context.get("sentences", []), *(s for group in fallback.values() for s in group)])


# --- регулярний вираз --------------------------------------------------------------------

def test_stems_and_patterns_are_cyrillic_only():
    for text in (*GENDERED_STEMS, *GENDERED_IRREGULAR, GENDERED_PAST_RE.pattern,
                 *(RETRY_PATTERNS[f] for f in NEW_RETRY_FORMS), *NEW_RETRY_FORMS):
        assert _latin_letters(text) == [], text


@pytest.mark.parametrize("word", [*NEW_RETRY_FORMS, "платив", "платила", "зробила", "вказав", "позначила", "ввів"])
def test_regex_finds_gendered_forms(word):
    assert _gendered(f"Ти {word} 3 000 грн.") == [word]


@pytest.mark.parametrize("text", [
    *NEUTRAL_FORMS, "борги закриються в жовтні 2028 р.", "план застарів", "залишилось 3 000 грн",
    "всі борги закрито", "внесено на 7 776 грн менше за план", "закрилися б через 20 міс.", "платити ще 1 500",
])
def test_regex_ignores_neutral_and_noun_agreed_forms(text):
    assert _gendered(text) == []


# --- детерміновані речення ---------------------------------------------------------------

def test_string_constants_have_no_gendered_forms():
    found = {s: _gendered(s) for module in (advisor_context_module, debt_outcome_module)
             for s in _string_constants(module)}
    assert {s: f for s, f in found.items() if f} == {}


def test_outcome_sentences_have_no_gendered_forms():
    sentences = [
        unresolved_sentence([date(2026, 11, 1)]),
        unresolved_sentence([date(2026, 10, 1), date(2026, 11, 1)]),
        outcome_sentence(STATUS_PAID_OFF, None, None, None),
        outcome_sentence(STATUS_PAID_OFF, date(2027, 3, 1), -2, -1500),
        outcome_sentence(STATUS_OK, None, None, None),
        *(outcome_sentence(STATUS_OK, date(2028, 10, 1), shift, diff)
          for shift in (-2, 0, 2, None) for diff in (-1500, 0, 1500, None)),
    ]
    assert [(s, _gendered(s)) for s in sentences if _gendered(s)] == []


async def test_context_without_plan_has_no_gendered_forms(db_session, real_user, clock):
    await _debts(db_session, real_user, clock["today"])
    context = await build_advisor_context(real_user.id, session=db_session)
    assert _gendered(_all_context_text(context)) == []


async def test_context_two_versions_closed_month_has_no_gendered_forms(db_session, real_user, clock):
    await _two_versions_november_without_payments(db_session, real_user, clock)
    for question in (None, "Чи я виконую план?", "Новий план кращий чи гірший?", "А якби платити ще 1 500?"):
        context = await build_advisor_context(real_user.id, session=db_session, question=question)
        text = _all_context_text(context)
        assert "внесено" in text
        assert _gendered(text) == [], question


async def test_context_with_entered_payment_has_no_gendered_forms(db_session, real_user, clock):
    from sqlalchemy import select

    from app.models.debt_plan import DebtPayment, DebtPlanSchedule

    await _debts(db_session, real_user, clock["today"])
    v1 = await _accept(db_session, real_user, 1000.0, clock["today"])
    debt_id = (await db_session.execute(
        select(DebtPlanSchedule.debt_id).where(DebtPlanSchedule.version_id == v1.id).limit(1))).scalar_one()
    db_session.add(DebtPayment(id="p-gender-1", user_id=real_user.id, debt_id=debt_id, paid_on=date(2026, 11, 20),
                               amount_kop=150000))
    await db_session.commit()
    clock["today"] = date(2026, 12, 10)
    context = await build_advisor_context(real_user.id, session=db_session, question="Чи я виконую план?")
    assert _gendered(_all_context_text(context)) == []


# --- правило й повторна генерація --------------------------------------------------------

@pytest.mark.parametrize("form", NEW_RETRY_FORMS)
def test_gendered_answer_is_violation(form):
    answer = f"У жовтні ти {form} 7 776 грн."
    violations = find_rule_violations(answer, {"sentences": ["Жовтень: внесено 7 776 грн."]}, "Чи я виконую план?")
    assert f"вираз «{form}»" in violations


@pytest.mark.parametrize("form", NEUTRAL_FORMS)
def test_neutral_answer_is_not_violation(form):
    answer = f"У жовтні {form}."
    assert find_rule_violations(answer, {"sentences": []}, "Чи я виконую план?") == []


def test_system_prompt_has_neutral_gender_rule():
    assert "Стать людини невідома" in SYSTEM_PROMPT
    assert "«внесено», «платіж отримано»" in SYSTEM_PROMPT


def test_examples_have_no_gendered_forms():
    assert _gendered(EXAMPLES_BLOCK) == []
