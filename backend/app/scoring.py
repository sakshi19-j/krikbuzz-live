from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ExtraType(StrEnum):
    NONE = "none"
    WIDE = "wide"
    NO_BALL = "no_ball"
    BYE = "bye"
    LEG_BYE = "leg_bye"
    PENALTY = "penalty"


@dataclass(frozen=True)
class Delivery:
    bat_runs: int
    extra_runs: int = 0
    extra_type: ExtraType = ExtraType.NONE
    runs_completed: int = 0
    wicket: bool = False
    next_batter: str | None = None

    def __post_init__(self) -> None:
        if min(self.bat_runs, self.extra_runs, self.runs_completed) < 0:
            raise ValueError("Runs cannot be negative.")
        if self.extra_type in {ExtraType.WIDE, ExtraType.NO_BALL} and self.extra_runs < 1:
            raise ValueError("Wides and no-balls must include at least one penalty run.")
        if self.extra_type == ExtraType.NONE and self.extra_runs:
            raise ValueError("Extra runs require an extra type.")

    @property
    def is_legal(self) -> bool:
        return self.extra_type not in {ExtraType.WIDE, ExtraType.NO_BALL}

    @property
    def total_runs(self) -> int:
        return self.bat_runs + self.extra_runs


@dataclass(frozen=True)
class Scoreboard:
    runs: int = 0
    wickets: int = 0
    legal_balls: int = 0
    striker: str = "batter-1"
    non_striker: str = "batter-2"

    @property
    def overs(self) -> str:
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"

    @property
    def run_rate(self) -> float:
        if self.legal_balls == 0:
            return 0.0
        return self.runs * 6 / self.legal_balls

    def apply(self, delivery: Delivery) -> Scoreboard:
        striker, non_striker = self.striker, self.non_striker
        if delivery.runs_completed % 2:
            striker, non_striker = non_striker, striker

        legal_balls = self.legal_balls + int(delivery.is_legal)
        if delivery.wicket and delivery.next_batter is not None:
            striker = delivery.next_batter
        if delivery.is_legal and legal_balls % 6 == 0:
            striker, non_striker = non_striker, striker

        return Scoreboard(
            runs=self.runs + delivery.total_runs,
            wickets=self.wickets + int(delivery.wicket),
            legal_balls=legal_balls,
            striker=striker,
            non_striker=non_striker,
        )
