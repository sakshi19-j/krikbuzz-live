import jwt
import pytest
from fastapi import HTTPException

from app.auth import require_admin
from app.models import User


def test_signup_always_creates_a_fan_and_login_returns_a_bearer_token(api_client):
    signup = api_client.post(
        "/api/auth/signup",
        json={
            "email": "  Fan@Example.com ",
            "password": "test-password-123",
            "name": "  Match Fan  ",
            "role": "admin",
        },
    )

    assert signup.status_code == 201
    created = signup.json()
    assert set(created) == {"token", "user"}
    assert created["user"]["email"] == "fan@example.com"
    assert created["user"]["name"] == "Match Fan"
    assert created["user"]["role"] == "fan"
    assert created["token"]

    login = api_client.post(
        "/api/auth/login",
        json={"email": "FAN@example.com", "password": "test-password-123"},
    )

    assert login.status_code == 200
    assert login.json()["user"]["id"] == created["user"]["id"]
    claims = jwt.decode(
        login.json()["token"],
        "test-only-signing-secret-at-least-32-chars",
        algorithms=["HS256"],
    )
    assert claims["sub"] == created["user"]["id"]


def test_signup_rejects_duplicate_email_case_insensitively(api_client):
    payload = {
        "email": "fan@example.com",
        "password": "test-password-123",
        "name": "Fan",
    }
    assert api_client.post("/api/auth/signup", json=payload).status_code == 201
    payload["email"] = "FAN@example.com"

    duplicate = api_client.post("/api/auth/signup", json=payload)

    assert duplicate.status_code == 409


def test_login_rejects_invalid_password(api_client):
    api_client.post(
        "/api/auth/signup",
        json={
            "email": "fan@example.com",
            "password": "test-password-123",
            "name": "Fan",
        },
    )

    response = api_client.post(
        "/api/auth/login",
        json={"email": "fan@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_admin_guard_rejects_fans():
    fan = User(
        email="fan@example.com",
        name="Fan",
        password_hash="unused",
        role="fan",
    )

    with pytest.raises(HTTPException) as error:
        require_admin(fan)

    assert error.value.status_code == 403
