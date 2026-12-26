import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import verify_password
from app.models import User, UserRole
from app.seed import _seed_user


def test_seed_users_have_fixed_roles_and_do_not_reset_existing_passwords(
    test_engine, monkeypatch
):
    monkeypatch.setenv("SEED_ADMIN_EMAIL", "owner@example.com")
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "admin-password-long-enough")
    monkeypatch.setenv("SEED_TEST_FAN_EMAIL", "fan@example.com")
    monkeypatch.setenv("SEED_TEST_FAN_PASSWORD", "fan-password-long-enough")

    with Session(test_engine) as session:
        _seed_user(session, "SEED_ADMIN", UserRole.ADMIN)
        _seed_user(session, "SEED_TEST_FAN", UserRole.FAN)
        session.commit()
        _seed_user(session, "SEED_ADMIN", UserRole.ADMIN)
        session.commit()

        admin = session.scalar(select(User).where(User.email == "owner@example.com"))
        fan = session.scalar(select(User).where(User.email == "fan@example.com"))

    assert admin is not None and admin.role == UserRole.ADMIN.value
    assert fan is not None and fan.role == UserRole.FAN.value
    assert verify_password("admin-password-long-enough", admin.password_hash)
    assert verify_password("fan-password-long-enough", fan.password_hash)


def test_seed_requires_explicit_credentials(monkeypatch):
    monkeypatch.delenv("SEED_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("SEED_ADMIN_PASSWORD", raising=False)

    with pytest.raises(RuntimeError, match="SEED_ADMIN_EMAIL and SEED_ADMIN_PASSWORD"):
        with Session() as session:
            _seed_user(session, "SEED_ADMIN", UserRole.ADMIN)
