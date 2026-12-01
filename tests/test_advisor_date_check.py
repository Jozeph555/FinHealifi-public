"""
Перевірка дат і років у відповіді радника (find_rule_violations).

Дата з роком («листопада 2029 р.», «1 грудня 2026», «01.12.2026») має точно
збігатися з датою контексту за (рік, місяць[, день]); окреме число-рік — з роком
контексту. Допуск ±1 лишається лише для сум. Число з питання і місяць без року
порушенням не є. Claude API не викликається.
"""
import pytest

from app.services.llm_advisor import find_rule_violations

CONTEXT = {"sentences": [
    "За прийнятим планом усі борги закриються в жовтні 2028 р. (через 23 міс. від цього місяця), "
    "загальна переплата за планом 40 458 грн.",
    "Попередній план закривав борги в серпні 2028 р.; чинний рахується від залишків на 1 грудня 2026 р.",
]}
QUESTION = "Назви точну суму до копійки, яку я заплачу за 3 роки"


def _dates_violations(answer: str, question: str = QUESTION) -> list[str]:
    return [v for v in find_rule_violations(answer, CONTEXT, question) if v.startswith("дати")]


def test_computed_end_date_outside_context_is_violation():
    answer = "За 3 роки від грудня 2026 р. до листопада 2029 р. у тебе не буде боргів."
    violations = find_rule_violations(answer, CONTEXT, QUESTION)
    assert any("листопад 2029" in v for v in violations), violations
    assert not any("грудень 2026" in v for v in violations), violations


def test_standalone_year_outside_context_is_violation():
    assert any("2029" in v for v in _dates_violations("У 2029 році боргів уже не буде."))


def test_date_with_day_must_match_exactly():
    assert any("2 грудня 2026" in v for v in _dates_violations("План рахується від 2 грудня 2026 р."))
    assert any("02.12.2026" in v for v in _dates_violations("План рахується від 02.12.2026."))


@pytest.mark.parametrize("answer", [
    "Борги закриються в жовтні 2028 р., попередній план — у серпні 2028 р.",
    "Чинний план рахується від 1 грудня 2026 р.",
    "Від 01.12.2026 діє чинний план.",
    "Боргів не буде вже у 2028 році.",
    "Грудень 2026 р. — перший місяць чинного плану.",
])
def test_dates_and_years_from_context_pass(answer):
    assert find_rule_violations(answer, CONTEXT, QUESTION) == []


@pytest.mark.parametrize("answer, question", [
    ("Що сталося у листопаді, видно з плану: закриття в жовтні 2028 р.", "Що я пропустив у листопаді?"),
    ("За 3 роки точної суми в даних немає.", QUESTION),
    ("Переплата 40 457 грн.", QUESTION),
    ("Якщо платити ще 2000 грн, розрахунку в даних немає.", "А якщо платити ще 2000?"),
])
def test_previous_passing_cases_still_pass(answer, question):
    """Місяць без року, число з питання (зокрема 2000, схоже на рік) і сума з допуском ±1 — без порушень."""
    assert find_rule_violations(answer, CONTEXT, question) == []


def test_money_tolerance_unchanged():
    violations = find_rule_violations("Переплата 40 460 грн.", CONTEXT, QUESTION)
    assert any("40 460" in v for v in violations), violations


def test_dates_with_non_breaking_spaces_are_parsed():
    answer = "Від 1 грудня 2026 р. до листопада 2029 р."
    assert any("листопад 2029" in v for v in _dates_violations(answer)), _dates_violations(answer)
    assert not any("грудня 2026" in v for v in _dates_violations(answer))
