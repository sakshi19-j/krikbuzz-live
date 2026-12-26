"""Generate and persist missing AI commentary for each demo delivery slot."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv
from sqlalchemy import case, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")

from app.ai import (  # noqa: E402
    AIRateLimitError,
    AIConfigurationError,
    AIProviderUnavailable,
    AIResponseError,
    CommentaryBatch,
    generate_groq_commentary_batch,
)
from app.database import get_engine  # noqa: E402
from app.live_match import DELIVERIES_PER_LOOP, DEMO_LOOP  # noqa: E402
from app.models import Ball, Match  # noqa: E402

logger = logging.getLogger(__name__)
FILL_BATCH_SIZE = 20
FILL_PAUSE_SECONDS = 30.0
CommentaryGenerator = Callable[
    [list[dict[str, int | str | bool]]],
    CommentaryBatch,
]


def _read_cached_lines(engine: Engine) -> dict[int, str]:
    with Session(engine) as session:
        rows = session.execute(
            select(Ball.seq, Ball.ai_commentary)
            .where(
                Ball.match_id == "demo",
                Ball.ai_commentary.is_not(None),
            )
            .order_by(Ball.seq)
        ).all()
    cached: dict[int, str] = {}
    for seq, text in rows:
        if text:
            cached.setdefault((seq - 1) % DELIVERIES_PER_LOOP, text)
    return cached


def _persist_cached_lines(engine: Engine, cached: dict[int, str]) -> None:
    if not cached:
        return
    with Session(engine) as session, session.begin():
        if session.get(Match, "demo") is None:
            raise LookupError("The seeded demo match does not exist.")
        session.execute(
            update(Ball)
            .where(Ball.match_id == "demo")
            .values(
                ai_commentary=case(
                    cached,
                    value=(Ball.seq - 1) % DELIVERIES_PER_LOOP,
                    else_=Ball.ai_commentary,
                )
            )
        )


def _delivery_payload(slot: int) -> dict[str, int | str | bool]:
    delivery = DEMO_LOOP[slot]
    return {
        "seq": slot + 1,
        "innings": delivery.innings,
        "over": delivery.over,
        "legal_ball_number": delivery.legal_ball_number,
        "batter": delivery.batter,
        "bowler": delivery.bowler,
        "bat_runs": delivery.bat_runs,
        "extra_runs": delivery.extra_runs,
        "extra_type": delivery.extra_type,
        "wicket": delivery.wicket,
    }


def fill_commentary(
    engine: Engine,
    generator: CommentaryGenerator = generate_groq_commentary_batch,
    *,
    batch_size: int = FILL_BATCH_SIZE,
    pause_seconds: float = FILL_PAUSE_SECONDS,
) -> int:
    if batch_size < 1 or pause_seconds < 0:
        raise ValueError("Batch size must be positive and pause cannot be negative.")

    cached = _read_cached_lines(engine)
    _persist_cached_lines(engine, cached)
    logger.info(
        "AI commentary cache coverage: %d/%d delivery slots.",
        len(cached),
        DELIVERIES_PER_LOOP,
    )
    missing = [slot for slot in range(DELIVERIES_PER_LOOP) if slot not in cached]

    try:
        for offset in range(0, len(missing), batch_size):
            slots = missing[offset : offset + batch_size]
            result = generator([_delivery_payload(slot) for slot in slots])
            lines_by_seq = {line.seq: line.text for line in result.lines}
            expected = {slot + 1 for slot in slots}
            if set(lines_by_seq) != expected:
                raise AIResponseError(
                    "Generated commentary did not match the requested delivery slots."
                )
            cached.update(
                {slot: lines_by_seq[slot + 1] for slot in slots}
            )
            _persist_cached_lines(engine, cached)
            logger.info(
                "AI commentary cache coverage: %d/%d delivery slots.",
                len(cached),
                DELIVERIES_PER_LOOP,
            )
            if offset + batch_size < len(missing):
                time.sleep(pause_seconds)
    finally:
        _persist_cached_lines(engine, cached)

    return len(cached)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(message)s",
    )
    engine = None
    try:
        engine = get_engine()
        covered = fill_commentary(engine)
    except AIRateLimitError as exc:
        print(f"{exc.provider} HTTP 429 limit: {exc.provider_message}")
        if exc.retry_after_seconds:
            print(f"Provider retry time: {exc.retry_after_seconds:.1f} seconds.")
        else:
            print("Provider did not include a retry time.")
        print(
            "Fill stopped; successful batches remain saved. Resume with "
            r".\.venv\Scripts\python.exe scripts\fill_commentary.py."
        )
        if engine is not None:
            print(
                "Cached delivery slots:",
                f"{len(_read_cached_lines(engine))}/{DELIVERIES_PER_LOOP}",
            )
        return 1
    except (AIConfigurationError, AIProviderUnavailable, AIResponseError) as exc:
        print(
            f"Commentary fill stopped ({type(exc).__name__}); successful batches "
            "remain saved. Resolve provider limits, then rerun "
            r".\.venv\Scripts\python.exe scripts\fill_commentary.py."
        )
        if engine is not None:
            print(
                "Cached delivery slots:",
                f"{len(_read_cached_lines(engine))}/{DELIVERIES_PER_LOOP}",
            )
        return 1
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    print(f"AI commentary coverage: {covered}/{DELIVERIES_PER_LOOP} delivery slots.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
