import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai import moderate_message
from app.auth import (
    AuthConfigurationError,
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    require_fan,
    verify_password,
)
from app.database import get_session
from app.live_match import advance_if_due, advance_locked, due_sequence
from app.live_ws import live_match_manager
from app.models import Ball, ChatMessage, Match, Prediction, User, UserRole
from app.moderation import is_blocklisted
from app.schemas import (
    AuthResponse,
    AskRequest,
    AskResponse,
    BallListResponse,
    ChatRequest,
    ChatResponse,
    LeaderboardEntry,
    LeaderboardResponse,
    LoginRequest,
    MatchResponse,
    PredictionRequest,
    PredictionResponse,
    SignupRequest,
    UserResponse,
)

router = APIRouter()
logger = logging.getLogger(__name__)
WS_MAX_LIFETIME_SECONDS = 270
AskIntent = Literal[
    "score",
    "run_rate",
    "top_scorer",
    "current_over",
    "last_ball",
    "leaderboard",
    "unsupported",
]


@router.post(
    "/api/auth/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(payload: SignupRequest, session: Session = Depends(get_session)) -> AuthResponse:
    if session.scalar(select(User.id).where(User.email == payload.email)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")

    user = User(
        email=payload.email,
        name=payload.name,
        password_hash=hash_password(payload.password),
        role=UserRole.FAN.value,
    )
    session.add(user)

    try:
        session.flush()
        token = create_access_token(user.id)
        session.commit()
        session.refresh(user)
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered.",
        ) from exc
    except AuthConfigurationError:
        session.rollback()
        raise

    return AuthResponse(token=token, user=UserResponse.model_validate(user))


@router.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, session: Session = Depends(get_session)) -> AuthResponse:
    user = session.scalar(select(User).where(User.email == payload.email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(user.id)
    return AuthResponse(token=token, user=UserResponse.model_validate(user))


@router.get("/api/matches", response_model=list[MatchResponse])
def list_matches(session: Session = Depends(get_session)) -> list[Match]:
    return list(session.scalars(select(Match).order_by(Match.created_at.desc())).all())


@router.get("/api/matches/{match_id}/balls", response_model=BallListResponse)
def list_balls(
    match_id: str,
    since: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> BallListResponse:
    match = session.scalar(select(Match).where(Match.id == match_id))
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    advance_if_due(session, match)
    session.commit()

    balls = session.scalars(
        select(Ball)
        .where(Ball.match_id == match_id, Ball.seq > since)
        .order_by(Ball.seq)
    ).all()
    return BallListResponse(balls=list(balls))


@router.post(
    "/api/matches/{match_id}/simulate",
    response_model=BallListResponse,
)
def simulate_match(
    match_id: str,
    _: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> BallListResponse:
    match = session.scalar(
        select(Match).where(Match.id == match_id).with_for_update()
    )
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    inserted = advance_locked(session, match)
    session.commit()
    return BallListResponse(balls=inserted)


@router.websocket("/ws")
async def live_match_socket(websocket: WebSocket) -> None:
    match_id = websocket.query_params.get("matchId")
    raw_since = websocket.query_params.get("since", "0")
    try:
        since = int(raw_since)
    except ValueError:
        await websocket.close(code=1008, reason="since must be a non-negative integer.")
        return
    if not match_id or since < 0:
        await websocket.close(code=1008, reason="A matchId and valid since cursor are required.")
        return

    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WS_MAX_LIFETIME_SECONDS
        try:
            connected = await asyncio.wait_for(
                live_match_manager.connect(websocket, match_id, since),
                timeout=max(0.0, deadline - loop.time()),
            )
        except TimeoutError:
            await websocket.close(
                code=1012,
                reason="Refreshing live connection.",
            )
            return
        if not connected:
            return
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                await websocket.close(
                    code=1012,
                    reason="Refreshing live connection.",
                )
                return
            try:
                await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=remaining,
                )
            except TimeoutError:
                await websocket.close(
                    code=1012,
                    reason="Refreshing live connection.",
                )
                return
    except WebSocketDisconnect:
        pass
    finally:
        await live_match_manager.disconnect(websocket)


def _next_over(session: Session, match: Match) -> tuple[int, int, int]:
    last_ball = session.scalar(
        select(Ball)
        .where(Ball.match_id == match.id)
        .order_by(Ball.seq.desc())
        .limit(1)
    )
    if last_ball is None:
        return 0, 1, 1

    if last_ball.over < 20:
        return last_ball.loop_no, last_ball.innings, last_ball.over + 1
    if last_ball.innings == 1:
        return last_ball.loop_no, 2, 1
    return last_ball.loop_no + 1, 1, 1


@router.post(
    "/api/matches/{match_id}/predictions",
    response_model=PredictionResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_prediction(
    match_id: str,
    payload: PredictionRequest,
    user: User = Depends(require_fan),
    session: Session = Depends(get_session),
) -> PredictionResponse:
    match = session.scalar(
        select(Match).where(Match.id == match_id).with_for_update()
    )
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    now = datetime.now(timezone.utc)
    advance_locked(session, match, now)
    if match.last_seq < due_sequence(match, now):
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Match is catching up; retry the prediction shortly.",
        )

    loop_no, innings, over = _next_over(session, match)
    if (payload.innings, payload.over) != (innings, over):
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Predictions are only accepted for the next over before its first delivery.",
        )

    existing = session.scalar(
        select(Prediction.id).where(
            Prediction.match_id == match_id,
            Prediction.loop_no == loop_no,
            Prediction.innings == innings,
            Prediction.over == over,
            Prediction.user_id == user.id,
        )
    )
    if existing is not None:
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A prediction already exists for this over.",
        )

    prediction = Prediction(
        match_id=match_id,
        loop_no=loop_no,
        innings=innings,
        over=over,
        user_id=user.id,
        bucket=payload.bucket,
    )
    session.add(prediction)
    try:
        session.commit()
        session.refresh(prediction)
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A prediction already exists for this over.",
        ) from exc
    return PredictionResponse.model_validate(prediction)


@router.get(
    "/api/matches/{match_id}/leaderboard",
    response_model=LeaderboardResponse,
)
def get_leaderboard(
    match_id: str,
    session: Session = Depends(get_session),
) -> LeaderboardResponse:
    match = session.scalar(select(Match).where(Match.id == match_id))
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    advance_if_due(session, match)
    session.commit()

    return _leaderboard_response(session, match_id)


def _leaderboard_response(session: Session, match_id: str) -> LeaderboardResponse:
    rows = session.execute(
        select(
            User.id,
            User.name,
            func.sum(Prediction.points).label("points"),
        )
        .join(Prediction, Prediction.user_id == User.id)
        .where(
            Prediction.match_id == match_id,
            Prediction.points.is_not(None),
        )
        .group_by(User.id, User.name)
        .order_by(func.sum(Prediction.points).desc(), User.name, User.id)
    ).all()
    entries = [
        LeaderboardEntry(
            rank=rank,
            user_id=row.id,
            name=row.name,
            points=int(row.points),
        )
        for rank, row in enumerate(rows, start=1)
    ]
    return LeaderboardResponse(entries=entries)


def _match_question_intent(question: str) -> AskIntent:
    normalized = re.sub(r"[^a-z0-9]+", " ", question.casefold()).strip()
    phrases = f" {normalized} "
    if any(
        phrase in phrases
        for phrase in (
            " top scorer ",
            " top run scorer ",
            " highest scorer ",
            " leading scorer ",
            " most runs ",
            " scored the most ",
            " top batter ",
            " top batsman ",
        )
    ):
        return "top_scorer"
    if any(
        phrase in phrases
        for phrase in (" run rate ", " runrate ", " scoring rate ")
    ):
        return "run_rate"
    if any(
        phrase in phrases
        for phrase in (" leaderboard ", " leader board ", " points ", " rankings ")
    ):
        return "leaderboard"
    if any(
        phrase in phrases
        for phrase in (" current over ", " which over ", " over are we ")
    ):
        return "current_over"
    if any(
        phrase in phrases
        for phrase in (" last ball ", " last delivery ", " previous ball ")
    ):
        return "last_ball"
    if any(
        keyword in phrases
        for keyword in (" score ", " runs ", " wickets ", " how many ")
    ):
        return "score"
    return "unsupported"


@router.post("/api/matches/{match_id}/ask", response_model=AskResponse)
def ask_match(
    match_id: str,
    payload: AskRequest,
    session: Session = Depends(get_session),
) -> AskResponse:
    match = session.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    intent = _match_question_intent(payload.question)
    if intent == "unsupported":
        return AskResponse(
            answer=(
                "I can answer questions about the score, run rate, top scorer, "
                "current over, last ball, or leaderboard."
            )
        )

    if intent == "leaderboard":
        entries = _leaderboard_response(session, match_id).entries
        if not entries:
            return AskResponse(answer="There are no completed predictions yet.")
        summary = "; ".join(
            f"{entry.name}: {entry.points} points" for entry in entries[:5]
        )
        return AskResponse(answer=f"Leaderboard: {summary}.")

    latest_ball = session.scalar(
        select(Ball)
        .where(Ball.match_id == match_id)
        .order_by(Ball.seq.desc())
        .limit(1)
    )
    if intent == "leaderboard":
        entries = _leaderboard_response(session, match_id).entries
        if not entries:
            return AskResponse(answer="There are no completed predictions yet.")
        top_entries = entries[:5]
        summary = "; ".join(
            f"{entry.name}: {entry.points} points" for entry in top_entries
        )
        return AskResponse(answer=f"Leaderboard: {summary}.")

    if latest_ball is None:
        return AskResponse(answer="No deliveries have been recorded yet.")
    if intent == "current_over":
        return AskResponse(
            answer=(
                f"Innings {latest_ball.innings}, over {latest_ball.over}; "
                f"the latest delivery was ball {latest_ball.legal_ball_number}."
            )
        )
    if intent == "last_ball":
        outcome = "wicket" if latest_ball.wicket else f"{latest_ball.total_runs} run(s)"
        if latest_ball.extra_type != "none":
            outcome = f"{latest_ball.extra_type.replace('_', ' ')}; {outcome}"
        return AskResponse(
            answer=(
                f"Ball {latest_ball.seq}: {latest_ball.batter} faced "
                f"{latest_ball.bowler}; {outcome}."
            )
        )

    deliveries = session.scalars(
        select(Ball).where(
            Ball.match_id == match_id,
            Ball.loop_no == latest_ball.loop_no,
            Ball.innings == latest_ball.innings,
        )
    ).all()
    runs = sum(ball.total_runs for ball in deliveries)
    wickets = sum(ball.wicket for ball in deliveries)
    legal_balls = sum(
        ball.extra_type not in {"wide", "no_ball"} for ball in deliveries
    )
    overs = f"{legal_balls // 6}.{legal_balls % 6}"
    run_rate = runs * 6 / legal_balls if legal_balls else 0.0
    if intent == "run_rate":
        return AskResponse(answer=f"The run rate is {run_rate:.2f}.")
    if intent == "top_scorer":
        runs_by_batter: dict[str, int] = {}
        for ball in deliveries:
            runs_by_batter[ball.batter] = (
                runs_by_batter.get(ball.batter, 0) + ball.bat_runs
            )
        batter, batter_runs = min(
            runs_by_batter.items(),
            key=lambda item: (-item[1], item[0]),
        )
        return AskResponse(
            answer=f"Top scorer is {batter} with {batter_runs} runs."
        )
    batting_team = match.home_team if latest_ball.innings == 1 else match.away_team
    return AskResponse(
        answer=(
            f"{batting_team} are {runs}/{wickets} after {overs} overs "
            f"(run rate {run_rate:.2f})."
        )
    )


def _recent_chat_count(session: Session, user_id: str) -> int:
    query_started = time.perf_counter()
    database_now = session.scalar(select(func.now()))
    cutoff = database_now - timedelta(seconds=10)
    count = session.scalar(
        select(func.count(ChatMessage.id)).where(
            ChatMessage.user_id == user_id,
            ChatMessage.created_at > cutoff,
        )
    )
    logger.info(
        "Chat rate-limit queries completed in %.1f ms.",
        (time.perf_counter() - query_started) * 1000,
    )
    return int(count or 0)


@router.post(
    "/api/matches/{match_id}/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_chat(
    match_id: str,
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ChatResponse:
    if is_blocklisted(payload.text):
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail="Message was rejected by moderation.",
        )
    user_id = user.id
    session.rollback()
    moderation_started = time.perf_counter()
    try:
        moderation_allowed = moderate_message(payload.text)
    finally:
        logger.info(
            "Chat moderation completed in %.1f ms.",
            (time.perf_counter() - moderation_started) * 1000,
        )
    if not moderation_allowed:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail="Message was rejected by moderation.",
        )

    checkout_started = time.perf_counter()
    try:
        session.connection()
    finally:
        logger.info(
            "Chat DB checkout after moderation ended after %.1f ms.",
            (time.perf_counter() - checkout_started) * 1000,
        )
    match_query_started = time.perf_counter()
    match = session.scalar(
        select(Match).where(Match.id == match_id).with_for_update()
    )
    logger.info(
        "Chat match lock/query completed in %.1f ms.",
        (time.perf_counter() - match_query_started) * 1000,
    )
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    advance_started = time.perf_counter()
    advance_locked(session, match)
    logger.info(
        "Chat match advancement completed in %.1f ms.",
        (time.perf_counter() - advance_started) * 1000,
    )

    user_query_started = time.perf_counter()
    locked_user = session.scalar(
        select(User).where(User.id == user_id).with_for_update()
    )
    logger.info(
        "Chat user lock/query completed in %.1f ms.",
        (time.perf_counter() - user_query_started) * 1000,
    )
    if locked_user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer exists.")

    if _recent_chat_count(session, locked_user.id) >= 5:
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Chat rate limit exceeded. Try again shortly.",
        )

    match.last_chat_seq += 1
    message = ChatMessage(
        match_id=match_id,
        seq=match.last_chat_seq,
        loop_no=match.current_loop,
        user_id=locked_user.id,
        text=payload.text,
    )
    session.add(message)
    commit_started = time.perf_counter()
    session.commit()
    logger.info(
        "Chat database commit completed in %.1f ms.",
        (time.perf_counter() - commit_started) * 1000,
    )
    return ChatResponse(
        seq=message.seq,
        user_id=locked_user.id,
        name=locked_user.name,
        text=message.text,
    )
