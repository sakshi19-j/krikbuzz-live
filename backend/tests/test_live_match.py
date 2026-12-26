from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.live_match import (
    BALL_INTERVAL_SECONDS,
    DELIVERIES_PER_LOOP,
    DEMO_LOOP,
    MAX_BACKFILL_PER_ADVANCE,
    RETAINED_LOOPS,
    advance_if_due,
    advance_locked,
    due_sequence,
)
from app.models import Ball, Match
from app.models import Prediction, User


def _match(started_at: datetime, last_seq: int = 0, current_loop: int = 0) -> Match:
    return Match(
        id="demo",
        title="Demo T20",
        home_team="Harbor Hawks",
        away_team="Metro Meteors",
        status="live",
        started_at=started_at,
        last_seq=last_seq,
        current_loop=current_loop,
    )


def test_demo_clock_and_delivery_pattern_are_repeatable():
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    match = _match(started_at)

    assert due_sequence(
        match,
        started_at + timedelta(seconds=BALL_INTERVAL_SECONDS - 0.01),
    ) == 0
    assert due_sequence(
        match,
        started_at + timedelta(seconds=BALL_INTERVAL_SECONDS),
    ) == 1
    assert len(DEMO_LOOP) == DELIVERIES_PER_LOOP == 248
    assert sum(ball.extra_type == "wide" for ball in DEMO_LOOP) == 4
    assert sum(ball.extra_type == "no_ball" for ball in DEMO_LOOP) == 4


def test_advance_caps_backfill_and_repeated_calls_do_not_duplicate(test_engine):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    now = started_at + timedelta(
        seconds=BALL_INTERVAL_SECONDS * (MAX_BACKFILL_PER_ADVANCE * 2 + 1)
    )
    with Session(test_engine, expire_on_commit=False) as session:
        with session.begin():
            match = _match(started_at)
            session.add(match)
            session.flush()

            first = advance_locked(session, match, now)
            assert len(first) == MAX_BACKFILL_PER_ADVANCE
            assert match.last_seq == MAX_BACKFILL_PER_ADVANCE
            assert all(ball.template_commentary for ball in first)

            second = advance_locked(session, match, now)
            third = advance_locked(session, match, now)
            repeated = advance_locked(session, match, now)

            assert len(second) == MAX_BACKFILL_PER_ADVANCE
            assert len(third) == 1
            assert repeated == []
            assert match.last_seq == MAX_BACKFILL_PER_ADVANCE * 2 + 1

        sequences = session.query(Ball.seq).order_by(Ball.seq).all()

    assert [row.seq for row in sequences] == list(range(1, 2 * MAX_BACKFILL_PER_ADVANCE + 2))


def test_advance_reuses_cached_ai_commentary_for_the_same_delivery_each_loop(
    test_engine,
):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    target_seq = 2 * DELIVERIES_PER_LOOP + 1
    with Session(test_engine, expire_on_commit=False) as session, session.begin():
        match = _match(
            started_at,
            last_seq=2 * DELIVERIES_PER_LOOP,
            current_loop=1,
        )
        session.add(match)
        session.add(
            Ball(
                match_id="demo",
                seq=1,
                loop_no=0,
                innings=DEMO_LOOP[0].innings,
                over=DEMO_LOOP[0].over,
                legal_ball_number=DEMO_LOOP[0].legal_ball_number,
                batter=DEMO_LOOP[0].batter,
                bowler=DEMO_LOOP[0].bowler,
                bat_runs=DEMO_LOOP[0].bat_runs,
                extra_runs=DEMO_LOOP[0].extra_runs,
                extra_type=DEMO_LOOP[0].extra_type,
                runs_completed=DEMO_LOOP[0].runs_completed,
                wicket=DEMO_LOOP[0].wicket,
                template_commentary="One run.",
                ai_commentary="Cached line.",
            )
        )
        session.add(
            Ball(
                match_id="demo",
                seq=DELIVERIES_PER_LOOP + 1,
                loop_no=1,
                innings=DEMO_LOOP[0].innings,
                over=DEMO_LOOP[0].over,
                legal_ball_number=DEMO_LOOP[0].legal_ball_number,
                batter=DEMO_LOOP[0].batter,
                bowler=DEMO_LOOP[0].bowler,
                bat_runs=DEMO_LOOP[0].bat_runs,
                extra_runs=DEMO_LOOP[0].extra_runs,
                extra_type=DEMO_LOOP[0].extra_type,
                runs_completed=DEMO_LOOP[0].runs_completed,
                wicket=DEMO_LOOP[0].wicket,
                template_commentary="One run.",
            )
        )
        session.flush()

        new_balls = advance_locked(
            session,
            match,
            started_at + timedelta(seconds=BALL_INTERVAL_SECONDS * target_seq),
        )

        assert len(new_balls) == 1
        assert new_balls[0].seq == target_seq
        assert new_balls[0].template_commentary
        assert new_balls[0].ai_commentary == "Cached line."


def test_advance_if_due_does_not_lock_match_before_next_delivery(test_engine, monkeypatch):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def unexpected_lock(*args, **kwargs):
        raise AssertionError("A not-yet-due match must not take the row lock.")

    monkeypatch.setattr("app.live_match._match_for_update", unexpected_lock)
    with Session(test_engine) as session, session.begin():
        match = _match(started_at)
        session.add(match)
        session.flush()

        result = advance_if_due(
            session,
            match,
            started_at + timedelta(seconds=BALL_INTERVAL_SECONDS - 0.01),
        )

        assert result.last_seq == 0


def test_advance_if_due_advances_due_match_once(test_engine):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    due_at = started_at + timedelta(seconds=BALL_INTERVAL_SECONDS)
    with Session(test_engine) as session, session.begin():
        match = _match(started_at)
        session.add(match)
        session.flush()

        first = advance_if_due(session, match, due_at)
        second = advance_if_due(session, first, due_at)

        assert first.last_seq == 1
        assert second.last_seq == 1
        assert session.query(Ball).count() == 1


def test_advance_if_due_skips_row_lock_when_postgres_try_lock_is_busy(
    test_engine, monkeypatch
):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def unexpected_row_lock(*args, **kwargs):
        raise AssertionError("A busy poller must not wait on the match row.")

    with Session(test_engine) as session, session.begin():
        match = _match(started_at)
        session.add(match)
        session.flush()
        monkeypatch.setattr(
            session,
            "get_bind",
            lambda: SimpleNamespace(
                dialect=SimpleNamespace(name="postgresql")
            ),
        )
        monkeypatch.setattr(session, "scalar", lambda statement: False)
        monkeypatch.setattr(
            "app.live_match._match_for_update",
            unexpected_row_lock,
        )

        result = advance_if_due(
            session,
            match,
            started_at + timedelta(seconds=BALL_INTERVAL_SECONDS),
        )

        assert result.last_seq == 0


def test_advance_retains_only_the_configured_number_of_loops(test_engine):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    last_seq = DELIVERIES_PER_LOOP * RETAINED_LOOPS
    with Session(test_engine, expire_on_commit=False) as session:
        with session.begin():
            match = _match(started_at, last_seq=last_seq, current_loop=RETAINED_LOOPS - 1)
            session.add(match)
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
                        bat_runs=0,
                        extra_runs=0,
                        extra_type="none",
                        runs_completed=0,
                        wicket=False,
                    ),
                    Ball(
                        match_id="demo",
                        seq=last_seq,
                        loop_no=RETAINED_LOOPS - 1,
                        innings=2,
                        over=20,
                        legal_ball_number=6,
                        batter="A",
                        bowler="B",
                        bat_runs=0,
                        extra_runs=0,
                        extra_type="none",
                        runs_completed=0,
                        wicket=False,
                    ),
                ]
            )
            session.flush()

            advance_locked(
                session,
                match,
                started_at
                + timedelta(seconds=BALL_INTERVAL_SECONDS * (last_seq + 1)),
            )

        rows = session.query(Ball.loop_no).order_by(Ball.loop_no).all()

    assert [row.loop_no for row in rows] == [RETAINED_LOOPS - 1, RETAINED_LOOPS]


def test_completed_over_scores_predictions_exactly_once(test_engine):
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    now = started_at + timedelta(seconds=BALL_INTERVAL_SECONDS * 6)
    with Session(test_engine, expire_on_commit=False) as session:
        with session.begin():
            match = _match(started_at)
            users = [
                User(email=f"{bucket}@example.com", name=bucket, password_hash="unused")
                for bucket in ("0-5", "6-10", "11+")
            ]
            session.add_all([match, *users])
            session.flush()
            session.add_all(
                [
                    Prediction(
                        match_id="demo",
                        loop_no=0,
                        innings=1,
                        over=1,
                        user_id=user.id,
                        bucket=user.name,
                    )
                    for user in users
                ]
            )
            session.flush()

            advance_locked(session, match, now)
            points = {
                prediction.bucket: prediction.points
                for prediction in session.query(Prediction).all()
            }
            repeated = advance_locked(session, match, now)

        assert points == {"0-5": 0, "6-10": 3, "11+": 10}
        assert repeated == []
