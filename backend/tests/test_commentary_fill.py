from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import AIProviderUnavailable, CommentaryBatch, CommentaryLine
from app.live_match import DELIVERIES_PER_LOOP
from app.models import Ball, Match
from scripts.fill_commentary import fill_commentary


def _add_balls(test_engine) -> None:
    with Session(test_engine) as session, session.begin():
        session.add(
            Match(
                id="demo",
                title="Demo T20",
                home_team="Harbor Hawks",
                away_team="Metro Meteors",
            )
        )
        session.add_all(
            [
                Ball(
                    match_id="demo",
                    seq=seq,
                    loop_no=0,
                    innings=1,
                    over=(seq - 1) // 6 + 1,
                    legal_ball_number=(seq - 1) % 6 + 1,
                    batter="A",
                    bowler="B",
                    bat_runs=0,
                    extra_runs=0,
                    extra_type="none",
                    runs_completed=0,
                    wicket=False,
                    ai_commentary=f"Cached {seq}."
                    if seq <= DELIVERIES_PER_LOOP - 8
                    else None,
                )
                for seq in range(1, DELIVERIES_PER_LOOP + 1)
            ]
            + [
                Ball(
                    match_id="demo",
                    seq=DELIVERIES_PER_LOOP + 1,
                    loop_no=1,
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
                )
            ]
        )


def test_commentary_fill_saves_each_batch_and_resumes_missing_slots(test_engine):
    _add_balls(test_engine)
    calls: list[list[dict[str, int | str | bool]]] = []

    def interrupted_generator(
        deliveries: list[dict[str, int | str | bool]],
    ) -> CommentaryBatch:
        calls.append(deliveries)
        if len(calls) == 2:
            raise AIProviderUnavailable("Providers are rate-limited.")
        return CommentaryBatch(
            lines=[
                CommentaryLine(seq=int(delivery["seq"]), text="Generated line.")
                for delivery in deliveries
            ]
        )

    try:
        fill_commentary(
            test_engine,
            interrupted_generator,
            batch_size=4,
            pause_seconds=0,
        )
    except AIProviderUnavailable:
        pass
    else:
        raise AssertionError("The provider outage should stop the fill.")

    with Session(test_engine) as session:
        first_loop = session.scalars(
            select(Ball).where(Ball.match_id == "demo").order_by(Ball.seq)
        ).all()
    assert sum(ball.ai_commentary is not None for ball in first_loop) >= (
        DELIVERIES_PER_LOOP - 4
    )
    assert first_loop[0].ai_commentary == first_loop[-1].ai_commentary

    resumed_calls: list[list[dict[str, int | str | bool]]] = []

    def resume_generator(
        deliveries: list[dict[str, int | str | bool]],
    ) -> CommentaryBatch:
        resumed_calls.append(deliveries)
        return CommentaryBatch(
            lines=[
                CommentaryLine(seq=int(delivery["seq"]), text="Resumed line.")
                for delivery in deliveries
            ]
        )

    coverage = fill_commentary(
        test_engine,
        resume_generator,
        batch_size=4,
        pause_seconds=0,
    )

    assert coverage == DELIVERIES_PER_LOOP
    assert len(resumed_calls) == 1
    assert [delivery["seq"] for delivery in resumed_calls[0]] == [
        DELIVERIES_PER_LOOP - 3,
        DELIVERIES_PER_LOOP - 2,
        DELIVERIES_PER_LOOP - 1,
        DELIVERIES_PER_LOOP,
    ]
    with Session(test_engine) as session:
        saved = session.scalars(
            select(Ball).where(Ball.match_id == "demo").order_by(Ball.seq)
        ).all()
    assert all(ball.ai_commentary for ball in saved)
