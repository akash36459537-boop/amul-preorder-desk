"""Complaint triage: LLM call, validation, one retry, fallback, and cosine similarity."""
import math
import os
import re
from enum import Enum

from pydantic import BaseModel, Field, ValidationError

import mock_desk_ai

SYSTEM_PROMPT = (
    "You triage customer complaints for a dairy parlour. Reply with one JSON object only, "
    'with exactly these keys: "category" (quality, delay, billing, staff, hygiene or other), '
    '"priority" (P1, P2 or P3), "sentiment" (negative, neutral or positive) and '
    '"summary" (3 to 200 characters).'
)
CORRECTION_PROMPT = (
    "Your previous reply did not match the required schema. Reply again with only a JSON "
    "object with the keys category, priority, sentiment and summary, using the allowed values."
)


class Category(str, Enum):
    quality = "quality"
    delay = "delay"
    billing = "billing"
    staff = "staff"
    hygiene = "hygiene"
    other = "other"


class Priority(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Sentiment(str, Enum):
    negative = "negative"
    neutral = "neutral"
    positive = "positive"


class ComplaintTriage(BaseModel):
    category: Category
    priority: Priority
    sentiment: Sentiment
    summary: str = Field(min_length=3, max_length=200)


def chat(messages: list[dict]) -> str:
    """Return the raw reply text from the backend selected by LLM_MODE."""
    mode = os.getenv("LLM_MODE") or "mock"
    if mode == "mock":
        return mock_desk_ai.mock_chat(messages)
    raise RuntimeError(f"No provider is implemented for LLM_MODE={mode!r}; use LLM_MODE=mock")


def _validate(raw: str) -> ComplaintTriage | None:
    try:
        return ComplaintTriage.model_validate_json(raw)
    except ValidationError:
        return None


NOBODY_HELPED = re.compile(r"\b(nobody|no one)\b[^.!?]*\bhelp(ed)?\b", re.IGNORECASE)


def apply_extra_rule(text: str, record: dict) -> dict:
    """Optional rule: 'nobody ... helped' in one sentence is a staff complaint.

    It only rescues replies the model left as 'other', so it cannot override a
    category that the model did recognise.
    """
    if record["category"] == "other" and NOBODY_HELPED.search(text):
        return {**record, "category": "staff"}
    return record


def triage_complaint(text: str) -> dict:
    """Return category, priority, sentiment, summary and needs_review. Retries once."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]
    reply = chat(messages)
    result = _validate(reply)
    if result is None:
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": CORRECTION_PROMPT})
        result = _validate(chat(messages))

    if result is None:
        # The extra rule is not applied to fallbacks: they go to a human as they are.
        return {
            "category": "other",
            "priority": "P3",
            "sentiment": "neutral",
            "summary": " ".join(text.split()[:12])[:200],
            "needs_review": True,
        }

    record = result.model_dump(mode="json")
    record["needs_review"] = False
    if os.getenv("TRIAGE_EXTRA_RULE") == "1":  # read at call time, off by default
        record = apply_extra_rule(text, record)
    return record


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """A . B / (|A| * |B|); 0.0 when either vector has zero length."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
