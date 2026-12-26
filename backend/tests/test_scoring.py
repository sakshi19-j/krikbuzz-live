import pytest

from app.scoring import Delivery, ExtraType, Scoreboard


def test_single_run_changes_ends():
    score = Scoreboard(striker="A", non_striker="B").apply(
        Delivery(bat_runs=1, runs_completed=1)
    )

    assert score.runs == 1
    assert (score.striker, score.non_striker) == ("B", "A")


def test_wide_adds_runs_without_counting_as_a_legal_ball():
    score = Scoreboard().apply(
        Delivery(bat_runs=0, extra_runs=1, extra_type=ExtraType.WIDE)
    )

    assert score.runs == 1
    assert score.legal_balls == 0
    assert score.overs == "0.0"


def test_sixth_legal_ball_completes_over_and_changes_ends():
    score = Scoreboard(
        runs=5,
        legal_balls=5,
        striker="A",
        non_striker="B",
    ).apply(Delivery(bat_runs=0))

    assert score.legal_balls == 6
    assert score.overs == "1.0"
    assert (score.striker, score.non_striker) == ("B", "A")
    assert score.run_rate == 5.0


def test_new_batter_takes_non_striker_end_after_wicket_on_last_ball():
    score = Scoreboard(
        legal_balls=5,
        striker="A",
        non_striker="B",
    ).apply(Delivery(bat_runs=0, wicket=True, next_batter="C"))

    assert score.legal_balls == 6
    assert (score.striker, score.non_striker) == ("B", "C")


def test_no_ball_penalty_is_not_counted_as_a_completed_run():
    score = Scoreboard(striker="A", non_striker="B").apply(
        Delivery(
            bat_runs=2,
            extra_runs=1,
            extra_type=ExtraType.NO_BALL,
            runs_completed=2,
        )
    )

    assert score.runs == 3
    assert score.legal_balls == 0
    assert (score.striker, score.non_striker) == ("A", "B")


def test_negative_runs_are_rejected():
    with pytest.raises(ValueError, match="Runs cannot be negative"):
        Delivery(bat_runs=-1)
