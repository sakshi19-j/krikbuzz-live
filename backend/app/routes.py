from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import AuthConfigurationError, create_access_token, hash_password, verify_password
from app.database import get_session
from app.models import Ball, Match, User, UserRole
from app.schemas import (
    AuthResponse,
    BallListResponse,
    LoginRequest,
    MatchResponse,
    SignupRequest,
    UserResponse,
)

router = APIRouter()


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
    if session.get(Match, match_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    balls = session.scalars(
        select(Ball)
        .where(Ball.match_id == match_id, Ball.seq > since)
        .order_by(Ball.seq)
    ).all()
    return BallListResponse(balls=list(balls))
