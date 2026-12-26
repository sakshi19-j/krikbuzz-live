from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.database import get_engine
from app.models import Ball, ChatMessage, Match, Prediction, User
from app.scoring import Delivery, ExtraType, Scoreboard

BALL_INTERVAL_SECONDS = 2.5
MAX_BACKFILL_PER_ADVANCE = 120
RETAINED_LOOPS = 20
COMMENTARY_BATCH_SIZE = 8
COMMENTARY_RETRY_SECONDS = 30
COMMENTARY_CLAIM_SECONDS = 30
RUN_PATTERN = (0, 1, 0, 4, 0, 1, 2, 0, 6, 1, 0, 0, 1, 0, 2, 4, 0, 1, 0, 0, 1, 2, 0, 1)
EXTRAS_BEFORE = {
    11: Delivery(bat_runs=0, extra_runs=1, extra_type=ExtraType.WIDE),
    47: Delivery(
        bat_runs=0,
        extra_runs=2,
        extra_type=ExtraType.WIDE,
        runs_completed=1,
    ),
    82: Delivery(
        bat_runs=1,
        extra_runs=1,
        extra_type=ExtraType.NO_BALL,
        runs_completed=1,
    ),
    107: Delivery(
        bat_runs=0,
        extra_runs=2,
        extra_type=ExtraType.NO_BALL,
        runs_completed=1,
    ),
}
WICKETS_AT = frozenset({19, 43, 71, 95, 113})
BUCKET_ORDER = ("0-5", "6-10", "11+")


@dataclass(frozen=True)
class DemoDelivery:
    innings: int
    over: int
    legal_ball_number: int
    batter: str
    bowler: str
    bat_runs: int
    extra_runs: int
    extra_type: str
    runs_completed: int
    wicket: bool


def _build_innings(innings: int, batting_team: str, bowling_team: str) -> list[DemoDelivery]:
    score = Scoreboard(
        striker=f"{batting_team} Batter 1",
        non_striker=f"{batting_team} Batter 2",
    )
    next_batter_number = 3
    deliveries: list[DemoDelivery] = []

    for legal_index in range(120):
        over = legal_index // 6 + 1
        legal_ball_number = legal_index % 6 + 1
        bowler = f"{bowling_team} Bowler {(over - 1) % 5 + 1}"

        extra = EXTRAS_BEFORE.get(legal_index)
        if extra is not None:
            deliveries.append(
                DemoDelivery(
                    innings=innings,
                    over=over,
                    legal_ball_number=legal_ball_number,
                    batter=score.striker,
                    bowler=bowler,
                    bat_runs=extra.bat_runs,
                    extra_runs=extra.extra_runs,
                    extra_type=extra.extra_type.value,
                    runs_completed=extra.runs_completed,
                    wicket=False,
                )
            )
            score = score.apply(extra)

        wicket = legal_index in WICKETS_AT
        runs = 0 if wicket else RUN_PATTERN[(legal_index + innings * 3) % len(RUN_PATTERN)]
        completed_runs = runs if runs < 4 else 0
        delivery = Delivery(
            bat_runs=runs,
            runs_completed=completed_runs,
            wicket=wicket,
            next_batter=f"{batting_team} Batter {next_batter_number}" if wicket else None,
        )
        deliveries.append(
            DemoDelivery(
                innings=innings,
                over=over,
                legal_ball_number=legal_ball_number,
                batter=score.striker,
                bowler=bowler,
                bat_runs=delivery.bat_runs,
                extra_runs=delivery.extra_runs,
                extra_type=ExtraType.NONE.value,
                runs_completed=delivery.runs_completed,
                wicket=delivery.wicket,
            )
        )
        score = score.apply(delivery)
        if wicket:
            next_batter_number += 1

    return deliveries


DEMO_LOOP = tuple(
    _build_innings(1, "Harbor Hawks", "Metro Meteors")
    + _build_innings(2, "Metro Meteors", "Harbor Hawks")
)
DELIVERIES_PER_LOOP = len(DEMO_LOOP)


class MatchNotFound(LookupError):
    pass


@dataclass(frozen=True)
class ChatEvent:
    seq: int
    user_id: str
    name: str
    text: str


@dataclass(frozen=True)
class CommentaryEvent:
    seq: int
    commentary_seq: int
    text: str


@dataclass(frozen=True)
class ReplayBatch:
    balls: list[Ball]
    chats: list[ChatEvent]
    earliest_seq: int | None
    latest_seq: int
    latest_chat_seq: int
    replay_expired: bool
    commentaries: list[CommentaryEvent] = field(default_factory=list)
    latest_commentary_seq: int = 0


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def due_sequence(match: Match, now: datetime | None = None) -> int:
    current_time = _utc(now or datetime.now(timezone.utc))
    started_at = _utc(match.started_at)
    elapsed = max(0.0, (current_time - started_at).total_seconds())
    return int(elapsed // BALL_INTERVAL_SECONDS)


def _match_for_update(session: Session, match_id: str) -> Match:
    match = session.scalar(
        select(Match)
        .where(Match.id == match_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if match is None:
        raise MatchNotFound(match_id)
    return match


def _bucket_for(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def _score_completed_overs(
    session: Session,
    match_id: str,
    deliveries: Iterable[Ball],
    scored_at: datetime,
) -> None:
    completed_overs = {
        (ball.loop_no, ball.innings, ball.over)
        for ball in deliveries
        if ball.legal_ball_number == 6 and ball.extra_type not in {
            ExtraType.WIDE.value,
            ExtraType.NO_BALL.value,
        }
    }

    for loop_no, innings, over in completed_overs:
        total_runs = session.scalar(
            select(func.coalesce(func.sum(Ball.bat_runs + Ball.extra_runs), 0)).where(
                Ball.match_id == match_id,
                Ball.loop_no == loop_no,
                Ball.innings == innings,
                Ball.over == over,
            )
        )
        predictions = session.scalars(
            select(Prediction)
            .where(
                Prediction.match_id == match_id,
                Prediction.loop_no == loop_no,
                Prediction.innings == innings,
                Prediction.over == over,
                Prediction.points.is_(None),
            )
            .with_for_update()
        ).all()
        actual_bucket = _bucket_for(int(total_runs or 0))
        actual_index = BUCKET_ORDER.index(actual_bucket)

        for prediction in predictions:
            predicted_index = BUCKET_ORDER.index(prediction.bucket)
            prediction.points = (
                10
                if prediction.bucket == actual_bucket
                else 3
                if abs(predicted_index - actual_index) == 1
                else 0
            )
            prediction.scored_at = scored_at


def _template_commentary(delivery: DemoDelivery) -> str:
    total_runs = delivery.bat_runs + delivery.extra_runs
    if delivery.wicket:
        return f"{delivery.batter} is out; {delivery.bowler} takes a wicket."
    if delivery.extra_type == ExtraType.WIDE.value:
        return f"Wide ball; {total_runs} run(s) added."
    if delivery.extra_type == ExtraType.NO_BALL.value:
        return f"No-ball; {total_runs} run(s) added."
    if delivery.bat_runs == 6:
        return f"{delivery.batter} launches it for six."
    if delivery.bat_runs == 4:
        return f"{delivery.batter} finds the boundary for four."
    if total_runs == 0:
        return f"Dot ball from {delivery.bowler}."
    return f"{delivery.batter} takes {total_runs} run(s)."


def advance_locked(
    session: Session,
    match: Match,
    now: datetime | None = None,
) -> list[Ball]:
    if match.id != "demo":
        return []

    current_time = _utc(now or datetime.now(timezone.utc))
    final_seq = min(
        due_sequence(match, current_time),
        match.last_seq + MAX_BACKFILL_PER_ADVANCE,
    )
    if final_seq <= match.last_seq:
        return []

    inserted: list[Ball] = []
    for seq in range(match.last_seq + 1, final_seq + 1):
        loop_no, delivery_index = divmod(seq - 1, DELIVERIES_PER_LOOP)
        delivery = DEMO_LOOP[delivery_index]
        inserted.append(
            Ball(
                match_id=match.id,
                seq=seq,
                loop_no=loop_no,
                innings=delivery.innings,
                over=delivery.over,
                legal_ball_number=delivery.legal_ball_number,
                batter=delivery.batter,
                bowler=delivery.bowler,
                bat_runs=delivery.bat_runs,
                extra_runs=delivery.extra_runs,
                extra_type=delivery.extra_type,
                runs_completed=delivery.runs_completed,
                wicket=delivery.wicket,
                template_commentary=_template_commentary(delivery),
            )
        )

    session.add_all(inserted)
    match.last_seq = final_seq
    match.current_loop = (final_seq - 1) // DELIVERIES_PER_LOOP
    session.flush()
    _score_completed_overs(session, match.id, inserted, current_time)

    oldest_loop = max(0, match.current_loop - RETAINED_LOOPS + 1)
    for model in (Ball, ChatMessage, Prediction):
        session.execute(
            delete(model).where(
                model.match_id == match.id,
                model.loop_no < oldest_loop,
            )
        )
    session.flush()
    return inserted


def advance_if_due(
    session: Session,
    match: Match,
    now: datetime | None = None,
) -> Match:
    current_time = _utc(now or datetime.now(timezone.utc))
    if match.id != "demo" or due_sequence(match, current_time) <= match.last_seq:
        return match

    if session.get_bind().dialect.name == "postgresql":
        # A transaction-scoped try-lock avoids queuing every Vercel instance on the match row.
        acquired = session.scalar(
            select(
                func.pg_try_advisory_xact_lock(
                    func.hashtextextended(match.id, 0)
                )
            )
        )
        if not acquired:
            return match

    locked_match = _match_for_update(session, match.id)
    advance_locked(session, locked_match, current_time)
    return locked_match


def advance_match(match_id: str, now: datetime | None = None) -> list[Ball]:
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            match = _match_for_update(session, match_id)
            return advance_locked(session, match, now)


def load_replay(
    match_id: str,
    since: int,
    now: datetime | None = None,
) -> ReplayBatch:
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            match = session.scalar(select(Match).where(Match.id == match_id))
            if match is None:
                raise MatchNotFound(match_id)
            match = advance_if_due(session, match, now)
            balls = session.scalars(
                select(Ball)
                .where(Ball.match_id == match_id, Ball.seq > since)
                .order_by(Ball.seq)
            ).all()
            earliest_seq = session.scalar(
                select(func.min(Ball.seq)).where(Ball.match_id == match_id)
            )
            latest_chat_seq = match.last_chat_seq
            return ReplayBatch(
                balls=list(balls),
                chats=[],
                earliest_seq=earliest_seq,
                latest_seq=max(match.last_seq, balls[-1].seq if balls else 0),
                latest_chat_seq=latest_chat_seq,
                replay_expired=earliest_seq is not None and since < earliest_seq - 1,
                latest_commentary_seq=match.last_commentary_seq,
            )


def poll_match(
    match_id: str,
    since: int,
    chat_since: int,
    now: datetime | None = None,
    commentary_since: int = 0,
) -> ReplayBatch:
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            match = session.scalar(select(Match).where(Match.id == match_id))
            if match is None:
                raise MatchNotFound(match_id)
            match = advance_if_due(session, match, now)
            balls = session.scalars(
                select(Ball)
                .where(Ball.match_id == match_id, Ball.seq > since)
                .order_by(Ball.seq)
            ).all()
            chat_rows = session.execute(
                select(
                    ChatMessage.seq,
                    ChatMessage.user_id,
                    User.name,
                    ChatMessage.text,
                )
                .join(User, User.id == ChatMessage.user_id)
                .where(
                    ChatMessage.match_id == match_id,
                    ChatMessage.seq > chat_since,
                )
                .order_by(ChatMessage.seq)
            ).all()
            chats = [
                ChatEvent(
                    seq=row.seq,
                    user_id=row.user_id,
                    name=row.name,
                    text=row.text,
                )
                for row in chat_rows
            ]
            commentary_rows = session.scalars(
                select(Ball)
                .where(
                    Ball.match_id == match_id,
                    Ball.ai_commentary_seq > commentary_since,
                    Ball.ai_commentary.is_not(None),
                )
                .order_by(Ball.ai_commentary_seq)
            ).all()
            commentaries = []
            for ball in commentary_rows:
                if ball.ai_commentary_seq is not None and ball.ai_commentary is not None:
                    commentaries.append(
                        CommentaryEvent(
                            seq=ball.seq,
                            commentary_seq=ball.ai_commentary_seq,
                            text=ball.ai_commentary,
                        )
                    )
            earliest_seq = session.scalar(
                select(func.min(Ball.seq)).where(Ball.match_id == match_id)
            )
            return ReplayBatch(
                balls=list(balls),
                chats=list(chats),
                earliest_seq=earliest_seq,
                latest_seq=max(match.last_seq, balls[-1].seq if balls else 0),
                latest_chat_seq=max(
                    match.last_chat_seq,
                    chats[-1].seq if chats else 0,
                ),
                replay_expired=earliest_seq is not None and since < earliest_seq - 1,
                commentaries=commentaries,
                latest_commentary_seq=max(
                    match.last_commentary_seq,
                    commentaries[-1].commentary_seq if commentaries else 0,
                ),
            )


def _reserve_commentary_batch(
    match_id: str,
) -> tuple[str, list[dict[str, int | str | bool]]]:
    if match_id != "demo":
        return str(uuid4()), []

    now = datetime.now(timezone.utc)
    claim_token = str(uuid4())
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            if session.get(Match, match_id) is None:
                raise MatchNotFound(match_id)
            deliveries = session.scalars(
                select(Ball)
                .where(
                    Ball.match_id == match_id,
                    Ball.ai_commentary.is_(None),
                    or_(
                        Ball.commentary_claimed_until.is_(None),
                        Ball.commentary_claimed_until < now,
                    ),
                    or_(
                        Ball.commentary_retry_after.is_(None),
                        Ball.commentary_retry_after <= now,
                    ),
                )
                .order_by(Ball.seq)
                .limit(COMMENTARY_BATCH_SIZE)
                .with_for_update(skip_locked=True)
            ).all()
            if not deliveries:
                return claim_token, []

            claimed_until = now + timedelta(seconds=COMMENTARY_CLAIM_SECONDS)
            payload = [
                {
                    "seq": ball.seq,
                    "innings": ball.innings,
                    "over": ball.over,
                    "legal_ball_number": ball.legal_ball_number,
                    "batter": ball.batter,
                    "bowler": ball.bowler,
                    "bat_runs": ball.bat_runs,
                    "extra_runs": ball.extra_runs,
                    "extra_type": ball.extra_type,
                    "wicket": ball.wicket,
                }
                for ball in deliveries
            ]
            for ball in deliveries:
                ball.commentary_claim_token = claim_token
                ball.commentary_claimed_until = claimed_until
            session.flush()
            return claim_token, payload


def _release_commentary_claim(claim_token: str) -> None:
    now = datetime.now(timezone.utc)
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            claimed = session.scalars(
                select(Ball).where(Ball.commentary_claim_token == claim_token)
            ).all()
            for ball in claimed:
                ball.commentary_claim_token = None
                ball.commentary_claimed_until = None
                ball.commentary_retry_after = now + timedelta(
                    seconds=COMMENTARY_RETRY_SECONDS
                )


def generate_pending_commentary(match_id: str) -> int:
    from app.ai import (
        AIConfigurationError,
        AIProviderUnavailable,
        AIResponseError,
        generate_commentary_batch,
    )

    claim_token, deliveries = _reserve_commentary_batch(match_id)
    if not deliveries:
        return 0

    try:
        result = generate_commentary_batch(deliveries)
    except (AIConfigurationError, AIProviderUnavailable, AIResponseError):
        _release_commentary_claim(claim_token)
        raise

    lines_by_seq = {line.seq: line.text for line in result.lines}
    with Session(get_engine(), expire_on_commit=False) as session:
        with session.begin():
            match = _match_for_update(session, match_id)
            claimed = session.scalars(
                select(Ball)
                .where(
                    Ball.match_id == match_id,
                    Ball.commentary_claim_token == claim_token,
                )
                .order_by(Ball.seq)
                .with_for_update()
            ).all()
            if [ball.seq for ball in claimed] != list(lines_by_seq):
                raise AIResponseError("The commentary claim changed before it could be saved.")

            for ball in claimed:
                ball.ai_commentary = lines_by_seq[ball.seq]
                match.last_commentary_seq += 1
                ball.ai_commentary_seq = match.last_commentary_seq
                ball.commentary_claim_token = None
                ball.commentary_claimed_until = None
                ball.commentary_retry_after = None

    return len(lines_by_seq)
