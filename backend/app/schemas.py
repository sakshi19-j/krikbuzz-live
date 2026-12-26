from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import UserRole


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("Name cannot be blank.")
        return name

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().casefold()


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().casefold()


class UserResponse(BaseModel):
    id: str
    email: EmailStr
    name: str
    role: UserRole

    model_config = ConfigDict(from_attributes=True)


class AuthResponse(BaseModel):
    token: str
    user: UserResponse


class MatchResponse(BaseModel):
    id: str
    title: str
    home_team: str
    away_team: str
    status: str

    model_config = ConfigDict(from_attributes=True)


class BallResponse(BaseModel):
    type: Literal["ball"] = "ball"
    seq: int
    loop_no: int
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
    total_runs: int

    model_config = ConfigDict(from_attributes=True)


class BallListResponse(BaseModel):
    balls: list[BallResponse]
