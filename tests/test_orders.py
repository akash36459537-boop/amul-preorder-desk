"""Part C: Scenario S. The tests run top to bottom against one seeded database."""
from datetime import date
from pathlib import Path

from conftest import auth

from app import config
from app.database import SessionLocal
from app.models import Product

ANALYTICS = "/admin/analytics/parlours"


def stock(product_id):
    with SessionLocal() as db:
        return db.get(Product, product_id).stock


def order(client, email, parlour_id, slot, *lines):
    body = {
        "parlour_id": parlour_id,
        "pickup_slot": slot,
        "items": [{"product_id": p, "quantity": q} for p, q in lines],
    }
    return client.post("/orders", json=body, headers=auth(client, email))


def set_status(client, email, order_id, status):
    return client.patch(
        f"/orders/{order_id}/status", json={"status": status}, headers=auth(client, email)
    )


def analytics(client):
    r = client.get(ANALYTICS, headers=auth(client, "admin@desk.test"))
    assert r.status_code == 200
    return [
        (x["parlour_id"], x["completed_orders"], x["completed_revenue_inr"], x["avg_order_value_inr"])
        for x in r.json()
    ]


def test_s0_analytics_on_fresh_seed(client):
    assert analytics(client) == [
        (3, 52, 31405, 603.9), (2, 44, 30370, 690.2), (1, 54, 27349, 506.5),
        (5, 26, 19095, 734.4), (4, 31, 9454, 305.0), (6, 0, 0, None),
    ]


def test_s1_place_order(client):
    assert (stock(4), stock(1)) == (51, 30)
    r = order(client, "customer1@mail.test", 1, "11:00", (4, 2), (1, 3))
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["id"], body["status"], body["total_inr"]) == (301, "placed", 685)
    assert (body["customer_id"], body["parlour_id"], body["pickup_slot"]) == (8, 1, "11:00")
    assert body["placed_on"] == date.today().isoformat()
    assert body["items"] == [
        {"product_id": 1, "name": "Chaas 200 ml", "quantity": 3, "unit_price_inr": 15},
        {"product_id": 4, "name": "Ghee 500 ml", "quantity": 2, "unit_price_inr": 320},
    ]
    assert (stock(4), stock(1)) == (49, 27)


def test_s2_five_orders(client):
    assert stock(15) == 28
    ids = []
    for _ in range(5):
        r = order(client, "customer1@mail.test", 3, "09:00", (15, 5))
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    assert ids == [302, 303, 304, 305, 306]
    assert stock(15) == 3


def test_s3_all_or_nothing(client):
    assert stock(11) == 33
    r = order(client, "customer1@mail.test", 3, "09:00", (11, 1), (15, 5))
    assert r.status_code == 409
    assert (stock(15), stock(11)) == (3, 33)


def test_s4_rejections(client):
    email = "customer1@mail.test"
    assert order(client, email, 1, "11:00", (4, 6)).status_code == 422
    assert order(client, email, 1, "10:00", (4, 1)).status_code == 422
    assert order(client, email, 1, "11:00").status_code == 422
    assert order(client, email, 1, "11:00", (4, 1), (4, 1)).status_code == 422
    assert order(client, email, 1, "11:00", (999, 1)).status_code == 404
    assert order(client, email, 1, "11:00", (6, 1)).status_code == 400
    assert order(client, email, 99, "11:00", (4, 1)).status_code == 404
    assert order(client, "admin@desk.test", 1, "11:00", (4, 1)).status_code == 403
    newest = client.get("/orders?limit=1", headers=auth(client, "admin@desk.test")).json()
    assert newest[0]["id"] == 306


def test_s5_visibility(client):
    assert client.get("/orders/301", headers=auth(client, "customer2@mail.test")).status_code == 404
    mine = auth(client, "customer1@mail.test")
    assert client.get("/orders/301", headers=mine).status_code == 200
    assert [o["id"] for o in client.get("/orders?limit=2", headers=mine).json()] == [306, 305]
    for query in ("limit=0", "limit=101", "skip=-1"):
        assert client.get(f"/orders?{query}", headers=mine).status_code == 422


def test_s6_status_rejections(client):
    assert set_status(client, "manager2@desk.test", 301, "accepted").status_code == 403
    assert set_status(client, "customer2@mail.test", 301, "cancelled").status_code == 404
    assert set_status(client, "customer1@mail.test", 301, "accepted").status_code == 403
    assert set_status(client, "manager1@desk.test", 301, "ready").status_code == 409
    assert set_status(client, "manager1@desk.test", 301, "bogus").status_code == 422


def test_s7_status_walk_and_notification(client):
    r = set_status(client, "manager1@desk.test", 301, "accepted")
    assert (r.status_code, r.json()["status"]) == (200, "accepted")
    assert set_status(client, "customer1@mail.test", 301, "cancelled").status_code == 409
    assert set_status(client, "manager1@desk.test", 301, "preparing").status_code == 200
    assert set_status(client, "manager1@desk.test", 301, "ready").status_code == 200
    lines = Path(config.NOTIFY_LOG).read_text(encoding="utf-8").splitlines()
    assert lines == ["ORDER 301 READY notify customer1@mail.test"]
    r = set_status(client, "admin@desk.test", 301, "collected")
    assert (r.status_code, r.json()["status"]) == (200, "collected")
    assert set_status(client, "admin@desk.test", 301, "cancelled").status_code == 409


def test_s8_cancel_restores_stock(client):
    assert stock(8) == 56
    r = order(client, "customer2@mail.test", 2, "13:00", (8, 4))
    assert (r.status_code, r.json()["id"]) == (201, 307)
    assert stock(8) == 52
    assert set_status(client, "customer2@mail.test", 307, "cancelled").status_code == 200
    assert stock(8) == 56


def test_s9_analytics_after_scenario(client):
    rows = analytics(client)
    assert next(r for r in rows if r[0] == 1) == (1, 55, 28034, 509.7)
    assert [r[0] for r in rows[:3]] == [3, 2, 1]
    assert rows[-1] == (6, 0, 0, None)


def test_s10_documents(client):
    url = "/parlours/1/documents"

    def upload(email, target=url):
        files = {"file": ("../../evil.txt", b"hello milk", "text/plain")}
        return client.post(target, files=files, headers=auth(client, email))

    r = upload("manager1@desk.test")
    assert r.status_code == 201, r.text
    assert r.json() == {"filename": "evil.txt", "size": 10}
    root = Path(config.UPLOAD_DIR).resolve()
    assert (root / "parlour_1" / "evil.txt").read_bytes() == b"hello milk"
    assert [p for p in root.rglob("*") if p.is_file()] == [root / "parlour_1" / "evil.txt"]
    assert not (root.parent / "evil.txt").exists()
    assert not (root.parent.parent / "evil.txt").exists()

    assert upload("manager2@desk.test").status_code == 403
    assert upload("customer1@mail.test").status_code == 403
    assert upload("customer1@mail.test", "/parlours/99/documents").status_code == 403
    assert upload("admin@desk.test", "/parlours/99/documents").status_code == 404

    manager = auth(client, "manager1@desk.test")
    r = client.get(f"{url}/evil.txt", headers=manager)
    assert (r.status_code, r.content) == (200, b"hello milk")
    assert client.get(f"{url}/nope.txt", headers=manager).status_code == 404


def test_s11_cors_preflight(client):
    def preflight(origin):
        return client.options("/orders", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })

    good = preflight("http://localhost:5500")
    assert good.status_code == 200
    assert good.headers["access-control-allow-origin"] == "http://localhost:5500"
    assert "access-control-allow-origin" not in preflight("http://evil.test").headers
