from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.ai import moderate_message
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


def test_chat_blocklist_and_database_rate_limit(api_client, test_engine, monkeypatch):
    _add_demo(test_engine, datetime.now(timezone.utc))
    headers = {"Authorization": f"Bearer {_signup(api_client)}"}
    checked_out_connections = 0

    def on_checkout(*_args):
        nonlocal checked_out_connections
        checked_out_connections += 1

    def on_checkin(*_args):
        nonlocal checked_out_connections
        checked_out_connections -= 1

    event.listen(test_engine, "checkout", on_checkout)
    event.listen(test_engine, "checkin", on_checkin)

    def moderate_without_holding_connection(_text):
        assert checked_out_connections == 0
        return True

    monkeypatch.setattr(
        "app.routes.moderate_message",
        moderate_without_holding_connection,
    )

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


def test_ai_moderation_rejects_abuse_and_fails_closed_without_provider_keys(
    api_client, test_engine, monkeypatch
):
    _add_demo(test_engine, datetime.now(timezone.utc))
    headers = {"Authorization": f"Bearer {_signup(api_client)}"}
    monkeypatch.setattr("app.routes.moderate_message", lambda text: False)

    rejected = api_client.post(
        "/api/matches/demo/chat",
        json={"text": "An abusive but not blocklisted message"},
        headers=headers,
    )
    assert rejected.status_code == 422

    monkeypatch.setattr("app.routes.moderate_message", moderate_message)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    unavailable = api_client.post(
        "/api/matches/demo/chat",
        json={"text": "A normal cricket comment"},
        headers=headers,
    )

    assert unavailable.status_code == 503
    with Session(test_engine) as session:
        assert session.scalar(select(func.count()).select_from(ChatMessage)) == 0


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


def test_ask_uses_database_values_without_ai_classification(
    api_client, test_engine, monkeypatch
):
    from app.models import Ball

    _add_demo(test_engine, datetime.now(timezone.utc))
    with Session(test_engine) as session, session.begin():
        match = session.scalar(select(Match).where(Match.id == "demo"))
        assert match is not None
        match.last_seq = 2
        session.add_all(
            [
                Ball(
                    match_id="demo",
                    seq=1,
                    loop_no=0,
                    innings=1,
                    over=1,
                    legal_ball_number=1,
                    batter="A",
                    bowler="B",
                    bat_runs=4,
                    extra_runs=0,
                    extra_type="none",
                    runs_completed=0,
                    wicket=False,
                ),
                Ball(
                    match_id="demo",
                    seq=2,
                    loop_no=0,
                    innings=1,
                    over=1,
                    legal_ball_number=2,
                    batter="A",
                    bowler="B",
                    bat_runs=0,
                    extra_runs=1,
                    extra_type="wide",
                    runs_completed=0,
                    wicket=False,
                ),
            ]
        )
    monkeypatch.setattr(
        "app.routes.classify_match_question",
        lambda question: pytest.fail("Ask must not call an LLM."),
        raising=False,
    )

    response = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "What is the score?"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "Harbor Hawks are 5/0 after 0.1 overs (run rate 30.00)."
    }

    run_rate = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "What is the run rate?"},
    )
    top_scorer = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "Who is the top scorer?"},
    )
    unsupported = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "What is the weather?"},
    )
    current_over = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "Which over are we in?"},
    )
    last_ball = api_client.post(
        "/api/matches/demo/ask",
        json={"question": "What happened on the last ball?"},
    )

    assert run_rate.status_code == 200
    assert run_rate.json() == {"answer": "The run rate is 30.00."}
    assert top_scorer.status_code == 200
    assert top_scorer.json() == {"answer": "Top scorer is A with 4 runs."}
    assert unsupported.status_code == 200
    assert "top scorer" in unsupported.json()["answer"]
    assert current_over.json() == {
        "answer": "Innings 1, over 1; the latest delivery was ball 2."
    }
    assert last_ball.json()["answer"].startswith("Ball 2:")
