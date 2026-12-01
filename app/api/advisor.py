"""
AI-радник: запитання-підказки й відповіді на запитання користувача.
"""
import logging
import traceback

import anthropic
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_current_user
from app.models.user import User
from app.services.advisor_context import build_advisor_context
from app.services.llm_advisor import generate_questions, answer_question

router = APIRouter(prefix="/advisor", tags=["advisor"])
logger = logging.getLogger(__name__)

# Повідомлення для клієнта; текст винятку в них не потрапляє.
ADVISOR_TIMEOUT_DETAIL = "Радник не встиг відповісти. Спробуй ще раз за хвилину."
ADVISOR_UNAVAILABLE_DETAIL = "Радник зараз недоступний. Спробуй ще раз трохи пізніше."
ADVISOR_FAILED_DETAIL = "Не вдалося отримати відповідь радника. Спробуй ще раз пізніше."

# Запитання, що показується першим, коли є порада щодо використання активу.
ASSET_ARBITRAGE_QUESTION = "Чи варто скористатися заощадженнями, щоб швидше закрити борг?"


class QuestionRequest(BaseModel):
    """Тіло запиту: запитання користувача."""
    question: str


def _advisor_http_error(endpoint: str, exc: Exception) -> HTTPException:
    """Пише в лог тип винятку й кадри стеку і повертає HTTPException з українським повідомленням.

    Текст винятку в лог і у відповідь не потрапляє: він може містити дані
    користувача (параметри SQL, фрагменти відповіді API).

    Returns:
        504 — таймаут моделі; 503 — інша помилка Anthropic API; 500 — будь-яка інша.
    """
    logger.error("радник (%s): запит не вдався: %s\n%s", endpoint, type(exc).__name__,
                 "".join(traceback.format_tb(exc.__traceback__)))
    if isinstance(exc, anthropic.APITimeoutError):
        return HTTPException(status_code=504, detail=ADVISOR_TIMEOUT_DETAIL)
    if isinstance(exc, anthropic.APIError):
        return HTTPException(status_code=503, detail=ADVISOR_UNAVAILABLE_DETAIL)
    return HTTPException(status_code=500, detail=ADVISOR_FAILED_DETAIL)


def _apply_asset_arbitrage_pin(questions: list[str], context: dict) -> list[str]:
    """Ставить ASSET_ARBITRAGE_QUESTION першим, якщо в контексті є порада щодо активу.

    Список обрізається до трьох запитань.
    """
    if context.get("asset_arbitrage"):
        return [ASSET_ARBITRAGE_QUESTION] + questions[:2]
    return questions


@router.get("/questions")
async def get_questions(
    current_user: User = Depends(get_current_user),
):
    """Генерує три запитання-підказки за поточним фінансовим станом користувача.

    Повертає також контекст, на якому вони побудовані. Повертає 504, якщо
    модель не відповіла вчасно, 503 — за іншої помилки Anthropic API, 500 — за
    будь-якої іншої помилки; detail — повідомлення українською без технічних деталей.
    """
    try:
        context = await build_advisor_context(current_user.id)
        questions = await generate_questions(context)
    except Exception as e:
        raise _advisor_http_error("questions", e) from None

    questions = _apply_asset_arbitrage_pin(questions, context)

    return {"questions": questions, "context_used": context}


@router.post("/answer")
async def get_answer(
    request: QuestionRequest,
    current_user: User = Depends(get_current_user),
):
    """Відповідає на запитання користувача й пропонує два наступні запитання.

    Повертає 504, якщо модель не відповіла вчасно, 503 — за іншої помилки
    Anthropic API, 500 — за будь-якої іншої помилки; detail — повідомлення
    українською без технічних деталей.
    """
    try:
        context = await build_advisor_context(current_user.id, question=request.question)
        answer, follow_up = await answer_question(request.question, context)
    except Exception as e:
        raise _advisor_http_error("answer", e) from None

    return {"answer": answer, "follow_up": follow_up}
