from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import create_access_token
from app.models import ChatMessage, Match, Prediction, User


def _add_demo(test_engine, started_at: datetime) -> None:
    with Session(test_engine) as session, session.begin():
        session.add(
            Match(
                id="demo",
                title="Demo T20",
                home_team="Harbor Hawks",
                away_team="Metro Meteors",
                status="live",
                started_at=started_at,
            )
        )


def _signup(api_client) -> str:
    response = api_client.post(
        "/api/auth/signup",
        json={
            "email": "live-fan@example.com",
            "password": "test-password-123",
            "name": "Live Fan",
        },
    )
    assert response.status_code == 201
    return response.json()["token"]


def test_prediction_is_for_the_upcoming_over_and_locks_at_its_first_ball(
    api_client, test_engine
):
    _add_demo(test_engine, datetime.now(timezone.utc) - timedelta(seconds=3))
    headers = {"Authorization": f"Bearer {_signup(api_client)}"}

    accepted = api_client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 2, "bucket": "6-10"},
        headers=headers,
    )
    duplicate = api_client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 2, "bucket": "0-5"},
        headers=headers,
    )

    assert accepted.status_code == 201
    assert duplicate.status_code == 409

    with Session(test_engine) as session, session.begin():
        match = session.scalar(select(Match).where(Match.id == "demo"))
        assert match is not None
        match.started_at = datetime.now(timezone.utc) - timedelta(seconds=20)

    locked = api_client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 2, "bucket": "11+"},
        headers=headers,
    )

    assert locked.status_code == 409


def test_chat_blocklist_and_database_rate_limit(api_client, test_engine):
    _add_demo(test_engine, datetime.now(timezone.utc))
    headers = {"Authorization": f"Bearer {_signup(api_client)}"}

    blocked = api_client.post(
        "/api/matches/demo/chat",
        json={"text": "This is free money!"},
        headers=headers,
    )
    assert blocked.status_code == 422

    responses = [
        api_client.post(
            "/api/matches/demo/chat",
            json={"text": f"Hello fans {index}"},
            headers=headers,
        )
        for index in range(5)
    ]
    limited = api_client.post(
        "/api/matches/demo/chat",
        json={"text": "One more message"},
        headers=headers,
    )

    assert all(response.status_code == 201 for response in responses)
    assert [response.json()["seq"] for response in responses] == [1, 2, 3, 4, 5]
    assert limited.status_code == 429
    with Session(test_engine) as session:
        assert session.scalar(select(func.count()).select_from(ChatMessage)) == 5


def test_manual_simulation_requires_admin_role(api_client, test_engine):
    _add_demo(test_engine, datetime.now(timezone.utc) - timedelta(seconds=3))
    fan_headers = {"Authorization": f"Bearer {_signup(api_client)}"}
    with Session(test_engine) as session, session.begin():
        admin = User(
            email="admin@example.com",
            name="Admin",
            password_hash="unused",
            role="admin",
        )
        session.add(admin)
        session.flush()
        admin_token = create_access_token(admin.id)

    denied = api_client.post("/api/matches/demo/simulate", headers=fan_headers)
    allowed = api_client.post(
        "/api/matches/demo/simulate",
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    assert denied.status_code == 403
    assert allowed.status_code == 200
    assert [ball["seq"] for ball in allowed.json()["balls"]] == [1]


def test_leaderboard_orders_scored_predictions_and_omits_pending_users(
    api_client, test_engine
):
    _add_demo(test_engine, datetime.now(timezone.utc))
    with Session(test_engine) as session, session.begin():
        users = [
            User(email=f"{name}@example.com", name=name, password_hash="unused")
            for name in ("Ari", "Bo", "Cy")
        ]
        session.add_all(users)
        session.flush()
        session.add_all(
            [
                Prediction(
                    match_id="demo",
                    loop_no=0,
                    innings=1,
                    over=index + 1,
                    user_id=user.id,
                    bucket="0-5",
                    points=points,
                )
                for index, (user, points) in enumerate(
                    zip(users, (10, 3, None), strict=True)
                )
            ]
        )

    response = api_client.get("/api/matches/demo/leaderboard")

    assert response.status_code == 200
    assert [
        (entry["rank"], entry["name"], entry["points"])
        for entry in response.json()["entries"]
    ] == [(1, "Ari", 10), (2, "Bo", 3)]
