import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import ArgumentError

from app.database import DatabaseConfigurationError, create_database_engine, get_engine
from app.main import app


def test_postgres_urls_use_psycopg_for_supabase_pooler():
    engine = create_database_engine(
        "postgresql://aws-0-us-east-1.pooler.supabase.com:6543/app"
    )

    assert engine.url.drivername == "postgresql+psycopg"
    assert engine.pool.size() == 1
    engine.dispose()


def test_postgres_urls_require_the_supabase_connection_pooler():
    with pytest.raises(DatabaseConfigurationError, match="pooler URI"):
        create_database_engine("postgresql://localhost:5432/app")


def test_pooler_uri_rejects_an_unencoded_at_sign_in_the_password():
    with pytest.raises(DatabaseConfigurationError, match="URL-encode"):
        create_database_engine(
            "postgresql://test-user:p@ss@aws-0-eu-west-1.pooler.supabase.com:6543/app"
        )


def test_database_backed_routes_fail_clearly_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_engine.cache_clear()

    response = TestClient(app).get("/api/matches")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "DATABASE_URL is required for database-backed routes."
    }


def test_invalid_database_url_is_not_silently_replaced():
    with pytest.raises(ArgumentError):
        create_database_engine("not a valid database URL")
