"""Part B: registration, login, tokens, middleware and roles."""
import logging
from datetime import timedelta

import jwt

from conftest import auth

from app import config
from app.database import SessionLocal
from app.models import User
from app.security import create_access_token

NEW_USER = {"full_name": "Test Person", "email": "New.Person@Mail.test", "password": "S3cret-pass!"}


def bearer(token):
    return {"Authorization": "Bearer " + token}


def test_register_success_ignores_role(client):
    r = client.post("/auth/register", json={**NEW_USER, "role": "admin"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "full_name", "email", "role", "parlour_id"}
    assert body["email"] == "new.person@mail.test"
    assert body["role"] == "customer"
    assert body["parlour_id"] is None


def test_duplicate_email_is_409_in_any_case(client):
    r = client.post("/auth/register", json={**NEW_USER, "email": "NEW.PERSON@MAIL.TEST"})
    assert r.status_code == 409


def test_register_80_byte_password_is_422_and_not_echoed(client):
    password = "é" * 40
    r = client.post("/auth/register", json={**NEW_USER, "email": "x@mail.test", "password": password})
    assert r.status_code == 422
    assert password not in r.text
    assert "x-process-time" in r.headers


def test_invalid_registration_input_is_422(client):
    for bad in ({"full_name": "A"}, {"email": "not-an-email"}, {"password": "short"}):
        r = client.post("/auth/register", json={**NEW_USER, **bad})
        assert r.status_code == 422, bad


def test_login_shape_and_claims(client):
    r = client.post("/auth/login", json={"email": "customer1@mail.test", "password": "Amul@2606"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 1800
    claims = jwt.decode(body["access_token"], config.JWT_SECRET, algorithms=["HS256"])
    assert claims["sub"] == "8"
    assert claims["role"] == "customer"
    assert "exp" in claims


def test_wrong_password_and_unknown_email_are_401(client):
    for email, password in (("customer1@mail.test", "wrong-password"), ("nobody@mail.test", "Amul@2606")):
        r = client.post("/auth/login", json={"email": email, "password": password})
        assert r.status_code == 401
        assert r.json() == {"detail": "Invalid email or password"}


def test_login_80_byte_password_is_401(client):
    r = client.post("/auth/login", json={"email": "customer1@mail.test", "password": "é" * 40})
    assert r.status_code == 401
    assert r.json() == {"detail": "Invalid email or password"}


def test_users_me_for_seed_accounts(client):
    expected = {
        "customer1@mail.test": (8, "customer", None),
        "manager1@desk.test": (2, "parlour_manager", 1),
        "admin@desk.test": (1, "admin", None),
    }
    for email, values in expected.items():
        body = client.get("/users/me", headers=auth(client, email)).json()
        assert (body["id"], body["role"], body["parlour_id"]) == values
        assert "hashed_password" not in body


def test_missing_malformed_and_forged_tokens_are_401(client):
    forged = jwt.encode(
        {"sub": "1", "role": "admin", "exp": 4102444800},
        "another-secret-which-is-also-32-bytes-long", algorithm="HS256",
    )
    for headers in ({}, {"Authorization": "Token abc"}, bearer(forged)):
        r = client.get("/users/me", headers=headers)
        assert r.status_code == 401
        assert "x-process-time" in r.headers


def test_expired_token_is_401_with_timing_header(client):
    token = create_access_token(8, "customer", expires_delta=timedelta(seconds=-5))
    r = client.get("/users/me", headers=bearer(token))
    assert r.status_code == 401
    assert "x-process-time" in r.headers


def test_token_for_missing_user_is_401(client):
    r = client.get("/users/me", headers=bearer(create_access_token(999999, "admin")))
    assert r.status_code == 401


def test_stored_password_is_a_bcrypt_hash(client):
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "new.person@mail.test").one()
    assert user.hashed_password != NEW_USER["password"]
    assert user.hashed_password.startswith("$2")


def test_role_check_on_admin_route(client):
    url = "/admin/analytics/parlours"
    assert client.get(url).status_code == 401
    for email in ("customer1@mail.test", "manager1@desk.test"):
        r = client.get(url, headers=auth(client, email))
        assert r.status_code == 403
        assert r.json() == {"detail": "Access Denied"}
    assert client.get(url, headers=auth(client, "admin@desk.test")).status_code == 200


def test_docs_has_timing_header(client):
    r = client.get("/docs")
    value = r.headers["x-process-time"]
    assert float(value) >= 0
    assert len(value.split(".")[1]) == 6


def test_logs_contain_no_password_or_hash(client, caplog):
    with caplog.at_level(logging.INFO, logger="desk"):
        auth(client, "customer1@mail.test")
    assert "POST /auth/login 200" in caplog.text
    assert "Amul@2606" not in caplog.text
    assert "$2b$" not in caplog.text
