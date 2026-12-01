"""
Температура моделі радника: ADVISOR_TEMPERATURE з оточення (за замовчуванням 0.0)
передається в кожен виклик Claude — відповідь, повторна генерація й запитання-підказки.
Claude API не викликається: клієнт моделі замінено заглушкою.
"""
import json
from types import SimpleNamespace

import pytest

import app.services.llm_advisor as llm_advisor
from app.core.config import read_advisor_temperature


def test_default_temperature_is_zero_without_env():
    assert read_advisor_temperature({}) == 0.0
    assert read_advisor_temperature({"ADVISOR_TEMPERATURE": ""}) == 0.0


def test_temperature_read_from_env():
    assert read_advisor_temperature({"ADVISOR_TEMPERATURE": "0.3"}) == 0.3


@pytest.mark.parametrize("raw", ["abc", "-0.1", "1.5", "nan"])
def test_invalid_temperature_raises(raw):
    with pytest.raises(RuntimeError, match="ADVISOR_TEMPERATURE"):
        read_advisor_temperature({"ADVISOR_TEMPERATURE": raw})


def _fake_client(monkeypatch, texts):
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text=texts[len(calls) - 1])])

    monkeypatch.setattr(llm_advisor, "client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    return calls


def _answer(text):
    return json.dumps({"answer": text, "follow_up": []}, ensure_ascii=False)


async def test_temperature_reaches_answer_and_retry_calls(monkeypatch):
    monkeypatch.setattr(llm_advisor, "ADVISOR_TEMPERATURE", 0.37)
    calls = _fake_client(monkeypatch, [_answer("Борги закриються через 9 міс."),
                                       _answer("Борги закриються через 11 міс.")])
    context = {"sentences": ["За планом усі борги закриються через 11 міс."]}
    await llm_advisor.answer_question("Коли я закрию борги?", context)
    assert len(calls) == 2
    assert [c["temperature"] for c in calls] == [0.37, 0.37]


async def test_temperature_reaches_questions_call(monkeypatch):
    monkeypatch.setattr(llm_advisor, "ADVISOR_TEMPERATURE", 0.2)
    calls = _fake_client(monkeypatch, ['["Коли я закрию борги?"]'])
    await llm_advisor.generate_questions({"sentences": ["За планом усі борги закриються через 11 міс."]})
    assert calls[0]["temperature"] == 0.2
