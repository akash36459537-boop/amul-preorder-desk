"""Part D. Order matters: the similarity queries run before any new complaint is created."""
from collections import Counter

import pytest

import mock_desk_ai
from conftest import auth

from app import triage
from app.database import SessionLocal
from app.models import Complaint

HAIR = "I found a hair strand in my ice cream tub and it was dirty."
SIMILAR = [
    ("waited a long time at the counter for my order",
     [(42, 0.507093), (27, 0.474342), (47, 0.424264)]),
    ("found a hair in my ice cream", [(10, 0.707107), (60, 0.707107), (24, 0.204124)]),
    ("I was charged twice on my bill", [(13, 0.436436), (18, 0.436436), (33, 0.436436)]),
    ("staff were rude at the counter", [(4, 0.3849), (59, 0.3849), (34, 0.365148)]),
    ("the dahi tasted sour and stale", [(31, 0.408248), (26, 0.377964), (51, 0.377964)]),
]


@pytest.fixture(autouse=True)
def rule_off(monkeypatch):
    monkeypatch.delenv("TRIAGE_EXTRA_RULE", raising=False)


def post(client, text, email="customer1@mail.test", parlour_id=1):
    return client.post(
        "/complaints", json={"parlour_id": parlour_id, "text": text}, headers=auth(client, email)
    )


def test_cosine_by_hand():
    assert triage.cosine_similarity([1, 0], [0, 1]) == 0
    assert abs(triage.cosine_similarity([3, 4], [3, 4]) - 1) < 1e-9
    assert triage.cosine_similarity([0, 0], [1, 0]) == 0.0


def test_mock_embedding_facts():
    vector = mock_desk_ai.mock_embed("The paneer was sour")
    assert len(vector) == 256
    assert [i for i, x in enumerate(vector) if x] == [150, 208]
    same = triage.cosine_similarity(vector, mock_desk_ai.mock_embed("sour paneer"))
    assert abs(same - 1) < 1e-9
    assert triage.cosine_similarity(vector, mock_desk_ai.mock_embed("hair in the ice cream")) == 0.0


def test_seed_distribution(client):
    with SessionLocal() as db:
        rows = db.query(Complaint).all()
    assert len(rows) == 60
    assert Counter(r.category for r in rows) == {
        "quality": 12, "delay": 12, "billing": 12, "hygiene": 12, "staff": 9, "other": 3,
    }
    assert Counter(r.priority for r in rows) == {"P1": 11, "P2": 23, "P3": 26}
    assert not any(r.needs_review for r in rows)


@pytest.mark.parametrize("query,expected", SIMILAR)
def test_reference_similarity_queries(client, query, expected):
    r = client.get(
        "/complaints/similar", params={"q": query, "k": 3}, headers=auth(client, "admin@desk.test")
    )
    assert r.status_code == 200, r.text
    assert [x["id"] for x in r.json()] == [i for i, _ in expected]
    for got, (_, score) in zip(r.json(), expected):
        assert got["score"] == pytest.approx(score, abs=1e-5)


def test_create_complaint(client):
    r = post(client, HAIR)
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["id"], body["category"], body["priority"]) == (61, "hygiene", "P1")
    assert (body["sentiment"], body["needs_review"]) == ("negative", False)
    with SessionLocal() as db:
        row = db.get(Complaint, 61)
    assert row.true_category is None and row.true_priority is None


def test_glitch_is_retried_once(client, monkeypatch):
    calls = []
    real_chat = triage.chat

    def counting_chat(messages):
        calls.append(len(messages))
        return real_chat(messages)

    monkeypatch.setattr(triage, "chat", counting_chat)
    r = post(client, "The paneer was sour #glitch please check")
    assert r.status_code == 201
    body = r.json()
    assert (body["category"], body["priority"], body["needs_review"]) == ("quality", "P2", False)
    assert calls == [2, 4]


def test_fallback_after_two_invalid_replies(client, monkeypatch):
    calls = []

    def bad_chat(messages):
        calls.append(1)
        return "this is not JSON"

    monkeypatch.setattr(triage, "chat", bad_chat)
    text = "one two three four five six seven eight nine ten eleven twelve thirteen"
    r = post(client, text)
    assert r.status_code == 201
    body = r.json()
    assert (body["category"], body["priority"], body["sentiment"]) == ("other", "P3", "neutral")
    assert body["needs_review"] is True
    assert body["summary"] == " ".join(text.split()[:12])
    assert len(calls) == 2


def test_extra_rule_is_off_unless_switched_on(monkeypatch):
    text = "Nobody at the counter helped me find my order."
    assert triage.triage_complaint(text)["category"] == "other"
    monkeypatch.setenv("TRIAGE_EXTRA_RULE", "1")
    assert triage.triage_complaint(text)["category"] == "staff"


def test_validation_and_roles(client):
    assert post(client, "too short").status_code == 422
    assert post(client, "x" * 501).status_code == 422
    assert post(client, HAIR, parlour_id=99).status_code == 404
    assert post(client, HAIR, email="admin@desk.test").status_code == 403
    customer = auth(client, "customer1@mail.test")
    assert client.get("/complaints", headers=customer).status_code == 403
    assert client.get("/complaints/similar?q=sour", headers=customer).status_code == 403
    admin = auth(client, "admin@desk.test")
    for query in ("q=ab", "q=sour&k=0", "q=sour&k=11"):
        assert client.get(f"/complaints/similar?{query}", headers=admin).status_code == 422


def test_manager_sees_only_own_parlour(client):
    manager = auth(client, "manager2@desk.test")
    listed = client.get("/complaints", headers=manager).json()
    assert listed and {c["parlour_id"] for c in listed} == {2}
    urgent = client.get("/complaints?priority=P1", headers=manager).json()
    assert {c["priority"] for c in urgent} <= {"P1"}
    with SessionLocal() as db:
        own = {c.id for c in db.query(Complaint).filter(Complaint.parlour_id == 2)}
    found = client.get("/complaints/similar?q=sour paneer&k=10", headers=manager).json()
    assert found and {c["id"] for c in found} <= own
