"""
Помилки AI-радника для клієнта й у лозі.

Клієнт Anthropic має явний таймаут ADVISOR_TIMEOUT_S і не більше
ADVISOR_MAX_RETRIES повторів. Таймаут моделі — 504, інша помилка API — 503,
будь-яка інша — 500; detail — українське повідомлення без тексту винятку. У
лог потрапляє лише тип винятку й кадри стеку, без тексту винятку, питання й
речень контексту. Мережа й БД не використовуються: контекст і виклик моделі
замінено заглушками.
"""
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx
import pytest
from fastapi import HTTPException

import app.api.advisor as advisor_api
import app.services.llm_advisor as llm_advisor
from app.api.advisor import (
    ADVISOR_FAILED_DETAIL,
    ADVISOR_TIMEOUT_DETAIL,
    ADVISOR_UNAVAILABLE_DETAIL,
    QuestionRequest,
    get_answer,
    get_questions,
)

SECRET = "SECRET-CTX-7731"
CONTEXT_SENTENCE = f"Кредитна картка: залишилось 38 670 грн ({SECRET})."
QUESTION = f"Чи я виконую план? {SECRET}-Q"
USER = SimpleNamespace(id="user-errors-test")
_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _api_status_error(status: int) -> anthropic.APIStatusError:
    response = httpx.Response(status, request=_REQUEST, json={"error": {"message": f"overloaded {SECRET}"}})
    return anthropic.APIStatusError(f"Error code: {status} {SECRET}", response=response, body=None)


@pytest.fixture
def context(monkeypatch):
    """Контекст радника без БД: build_advisor_context повертає одне речення з SECRET."""
    ctx = {"sentences": [CONTEXT_SENTENCE], "fallback_sentences": {}}
    monkeypatch.setattr(advisor_api, "build_advisor_context", AsyncMock(return_value=ctx))
    return ctx


def _model_raises(monkeypatch, exc: Exception):
    monkeypatch.setattr(llm_advisor.client.messages, "create", AsyncMock(side_effect=exc))


def test_client_has_explicit_timeout_and_single_retry():
    assert llm_advisor.ADVISOR_TIMEOUT_S == 15.0
    assert llm_advisor.ADVISOR_MAX_RETRIES == 1
    assert llm_advisor.client.timeout == 15.0
    assert llm_advisor.client.max_retries == 1


CASES = [
    (anthropic.APITimeoutError(request=_REQUEST), 504, ADVISOR_TIMEOUT_DETAIL),
    (anthropic.APIConnectionError(request=_REQUEST), 503, ADVISOR_UNAVAILABLE_DETAIL),
    (_api_status_error(529), 503, ADVISOR_UNAVAILABLE_DETAIL),
    (RuntimeError(f"Connection error. {SECRET}"), 500, ADVISOR_FAILED_DETAIL),
]


@pytest.mark.parametrize(("exc", "status", "detail"), CASES)
async def test_answer_error_is_ukrainian_without_internals(monkeypatch, caplog, context, exc, status, detail):
    _model_raises(monkeypatch, exc)
    with caplog.at_level(logging.DEBUG), pytest.raises(HTTPException) as info:
        await get_answer(QuestionRequest(question=QUESTION), current_user=USER)
    assert info.value.status_code == status
    assert info.value.detail == detail
    for leaked in ("Connection error", "timed out", SECRET, "Error code"):
        assert leaked not in info.value.detail
    assert type(exc).__name__ in caplog.text
    for leaked in (SECRET, CONTEXT_SENTENCE, QUESTION, USER.id):
        assert leaked not in caplog.text


@pytest.mark.parametrize(("exc", "status", "detail"), CASES)
async def test_questions_error_is_ukrainian_without_internals(monkeypatch, caplog, context, exc, status, detail):
    _model_raises(monkeypatch, exc)
    with caplog.at_level(logging.DEBUG), pytest.raises(HTTPException) as info:
        await get_questions(current_user=USER)
    assert info.value.status_code == status
    assert info.value.detail == detail
    assert SECRET not in info.value.detail
    for leaked in (SECRET, CONTEXT_SENTENCE, USER.id):
        assert leaked not in caplog.text


async def test_context_build_error_is_500_without_internals(monkeypatch, caplog):
    monkeypatch.setattr(advisor_api, "build_advisor_context",
                        AsyncMock(side_effect=ValueError(f"[parameters: ('{USER.id}', '{SECRET}')]")))
    with caplog.at_level(logging.DEBUG), pytest.raises(HTTPException) as info:
        await get_answer(QuestionRequest(question=QUESTION), current_user=USER)
    assert info.value.status_code == 500
    assert info.value.detail == ADVISOR_FAILED_DETAIL
    assert "ValueError" in caplog.text
    for leaked in (SECRET, USER.id, QUESTION):
        assert leaked not in caplog.text


def test_details_are_ukrainian():
    for detail in (ADVISOR_TIMEOUT_DETAIL, ADVISOR_UNAVAILABLE_DETAIL, ADVISOR_FAILED_DETAIL):
        assert detail.startswith("Радник") or detail.startswith("Не вдалося")
        assert not any("a" <= ch.lower() <= "z" for ch in detail), detail
