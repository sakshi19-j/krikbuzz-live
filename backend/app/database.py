from collections.abc import Generator
from functools import lru_cache
import os

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()


class DatabaseConfigurationError(RuntimeError):
    pass


class DatabaseNotConfigured(DatabaseConfigurationError):
    pass


def create_database_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    connect_args: dict[str, object] = {}
    engine_options: dict[str, object] = {"pool_pre_ping": True}

    if url.drivername in {"postgres", "postgresql"} or url.drivername.startswith("postgresql+"):
        if (
            not url.host
            or "@" in url.host
            or not url.host.endswith(".pooler.supabase.com")
        ):
            raise DatabaseConfigurationError(
                "DATABASE_URL must use a valid Supabase pooler URI; URL-encode reserved password characters."
            )
        url = url.set(drivername="postgresql+psycopg")
        connect_args["prepare_threshold"] = None
        engine_options.update(
            pool_size=2,
            max_overflow=0,
            pool_timeout=5,
            pool_recycle=300,
        )
    elif url.drivername.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    return create_engine(url, connect_args=connect_args, **engine_options)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise DatabaseNotConfigured("DATABASE_URL is required for database-backed routes.")
    return create_database_engine(database_url)


def get_session() -> Generator[Session, None, None]:
    session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    with session_factory() as session:
        yield session
