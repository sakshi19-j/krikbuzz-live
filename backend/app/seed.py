import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import get_engine
from app.models import User, UserRole


def _seed_user(session: Session, prefix: str, role: UserRole) -> None:
    email = os.getenv(f"{prefix}_EMAIL", "").strip().casefold()
    password = os.getenv(f"{prefix}_PASSWORD", "")
    if not email or not password:
        raise RuntimeError(f"{prefix}_EMAIL and {prefix}_PASSWORD must be set before seeding.")
    if len(password) < 12:
        raise RuntimeError(f"{prefix}_PASSWORD must contain at least 12 characters.")

    existing = session.scalar(select(User).where(User.email == email))
    if existing is not None:
        if existing.role != role.value:
            raise RuntimeError(f"Seeded account {email} already exists with a different role.")
        return

    session.add(
        User(
            email=email,
            name="Administrator" if role == UserRole.ADMIN else "Test Fan",
            password_hash=hash_password(password),
            role=role.value,
        )
    )


def main() -> None:
    engine = get_engine()
    with Session(engine) as session:
        _seed_user(session, "SEED_ADMIN", UserRole.ADMIN)
        _seed_user(session, "SEED_TEST_FAN", UserRole.FAN)
        session.commit()


if __name__ == "__main__":
    main()
