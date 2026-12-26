from functools import lru_cache
import json
import logging
import os
from threading import Lock
import time
from typing import Literal, TypeVar, overload

import httpx
from google import genai
from google.genai import types
from google.genai._interactions import APIError as GeminiInteractionsAPIError
from google.genai.errors import APIError as GeminiAPIError
from groq import APIError as GroqAPIError
from groq import Groq
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)

AI_TIMEOUT_SECONDS = 2.0
RATE_LIMIT_BACKOFF_SECONDS = 60.0
MAX_RATE_LIMIT_BACKOFF_SECONDS = 300.0
ModelT = TypeVar("ModelT", bound=BaseModel)
QuestionIntent = Literal["score", "current_over", "last_ball", "leaderboard", "unsupported"]
_provider_cooldowns: dict[str, float] = {}
_provider_rate_limit_counts: dict[str, int] = {}
_provider_cooldown_lock = Lock()


class AIConfigurationError(RuntimeError):
    pass


class AIProviderUnavailable(RuntimeError):
    pass


class AIResponseError(RuntimeError):
    pass


class ModerationResult(BaseModel):
    abusive: bool

    model_config = ConfigDict(extra="forbid")


class QuestionClassification(BaseModel):
    intent: QuestionIntent

    model_config = ConfigDict(extra="forbid")


class CommentaryLine(BaseModel):
    seq: int
    text: str = Field(min_length=1, max_length=240)

    model_config = ConfigDict(extra="forbid")


class CommentaryBatch(BaseModel):
    lines: list[CommentaryLine]

    model_config = ConfigDict(extra="forbid")


@lru_cache(maxsize=1)
def _gemini_client(api_key: str) -> genai.Client:
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=int(AI_TIMEOUT_SECONDS * 1000),
            retry_options=types.HttpRetryOptions(
                attempts=1,
                http_status_codes=[408],
            ),
        ),
    )


@lru_cache(maxsize=1)
def _groq_client(api_key: str) -> Groq:
    return Groq(api_key=api_key, timeout=AI_TIMEOUT_SECONDS, max_retries=0)


def _provider_keys() -> list[tuple[str, str]]:
    providers = [
        ("Gemini", os.getenv("GEMINI_API_KEY", "").strip()),
        ("Groq", os.getenv("GROQ_API_KEY", "").strip()),
    ]
    configured = [(name, key) for name, key in providers if key]
    if not configured:
        raise AIConfigurationError(
            "Configure GEMINI_API_KEY or GROQ_API_KEY to enable AI features."
        )
    return configured


def _provider_rate_limit_status(error: Exception) -> int | None:
    response = getattr(error, "response", None)
    candidates = (
        getattr(error, "status_code", None),
        getattr(error, "code", None),
        getattr(error, "status", None),
        getattr(response, "status_code", None),
    )
    for candidate in candidates:
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            return candidate
    return None


def _retry_after_seconds(error: Exception) -> float:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    raw_value = headers.get("retry-after") if headers is not None else None
    try:
        retry_after = float(raw_value)
    except (TypeError, ValueError):
        return 0.0
    return min(max(retry_after, 0.0), MAX_RATE_LIMIT_BACKOFF_SECONDS)


def _provider_cooldown_remaining(provider: str) -> float:
    with _provider_cooldown_lock:
        return max(0.0, _provider_cooldowns.get(provider, 0.0) - time.monotonic())


def _record_rate_limit(provider: str, error: Exception) -> bool:
    if _provider_rate_limit_status(error) != 429:
        return False

    retry_after = _retry_after_seconds(error)
    with _provider_cooldown_lock:
        failure_count = _provider_rate_limit_counts.get(provider, 0) + 1
        _provider_rate_limit_counts[provider] = failure_count
        exponential_backoff = min(
            RATE_LIMIT_BACKOFF_SECONDS * (2 ** min(failure_count - 1, 3)),
            MAX_RATE_LIMIT_BACKOFF_SECONDS,
        )
        delay = min(
            max(exponential_backoff, retry_after),
            MAX_RATE_LIMIT_BACKOFF_SECONDS,
        )
        _provider_cooldowns[provider] = max(
            _provider_cooldowns.get(provider, 0.0),
            time.monotonic() + delay,
        )
    return True


def _clear_provider_cooldown(provider: str) -> None:
    with _provider_cooldown_lock:
        _provider_cooldowns.pop(provider, None)
        _provider_rate_limit_counts.pop(provider, None)


def _groq_schema(schema: dict[str, object]) -> dict[str, object]:
    raw_definitions = schema.get("$defs")
    definitions = raw_definitions if isinstance(raw_definitions, dict) else {}

    def inline(value: object) -> object:
        if isinstance(value, list):
            return [inline(item) for item in value]
        if not isinstance(value, dict):
            return value
        reference = value.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/$defs/"):
            definition = definitions.get(reference.rsplit("/", 1)[-1])
            if not isinstance(definition, dict):
                raise AIResponseError("Structured schema contains an unknown reference.")
            return inline(definition)
        return {
            key: inline(item)
            for key, item in value.items()
            if key not in {"$defs", "title"}
        }

    result = inline(schema)
    if not isinstance(result, dict):
        raise AIResponseError("Structured schema must be a JSON object.")
    return result


def _call_gemini(
    api_key: str,
    system_instruction: str,
    prompt: str,
    schema: dict[str, object] | None,
) -> str:
    if schema is not None:
        interaction = _gemini_client(api_key).interactions.create(
            model=os.getenv("GEMINI_MODEL", "gemini-helium"),
            input=prompt,
            system_instruction=system_instruction,
            store=False,
            timeout=AI_TIMEOUT_SECONDS,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
        )
    else:
        interaction = _gemini_client(api_key).interactions.create(
            model=os.getenv("GEMINI_MODEL", "gemini-helium"),
            input=prompt,
            system_instruction=system_instruction,
            store=False,
            timeout=AI_TIMEOUT_SECONDS,
        )
    output = interaction.output_text
    if not isinstance(output, str) or not output.strip():
        raise AIResponseError("Gemini returned no text.")
    return output.strip()


def _call_groq(
    api_key: str,
    system_instruction: str,
    prompt: str,
    schema: dict[str, object] | None,
) -> str:
    client = _groq_client(api_key)
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": prompt},
    ]
    if schema is not None:
        response = client.chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            messages=messages,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "krikbuzz_response",
                    "strict": True,
                    "schema": _groq_schema(schema),
                },
            },
        )
    else:
        response = client.chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            messages=messages,
        )
    output = response.choices[0].message.content
    if not isinstance(output, str) or not output.strip():
        raise AIResponseError("Groq returned no text.")
    return output.strip()


@overload
def generate_text(
    system_instruction: str,
    prompt: str,
    response_model: type[ModelT],
) -> ModelT: ...


@overload
def generate_text(
    system_instruction: str,
    prompt: str,
    response_model: None = None,
) -> str: ...


def generate_text(
    system_instruction: str,
    prompt: str,
    response_model: type[ModelT] | None = None,
) -> str | ModelT:
    schema = response_model.model_json_schema() if response_model is not None else None

    for provider, api_key in _provider_keys():
        cooldown_remaining = _provider_cooldown_remaining(provider)
        if cooldown_remaining:
            logger.info(
                "%s is rate-limited; skipping it for %.1f more seconds.",
                provider,
                cooldown_remaining,
            )
            continue

        try:
            provider_started = time.perf_counter()
            if provider == "Gemini":
                output = _call_gemini(api_key, system_instruction, prompt, schema)
            else:
                output = _call_groq(api_key, system_instruction, prompt, schema)
            _clear_provider_cooldown(provider)
            provider_elapsed_ms = (time.perf_counter() - provider_started) * 1000
            if response_model is None:
                logger.info(
                    "%s AI request completed in %.1f ms.",
                    provider,
                    provider_elapsed_ms,
                )
                return output
            try:
                result = response_model.model_validate_json(output)
                logger.info(
                    "%s AI request completed in %.1f ms.",
                    provider,
                    provider_elapsed_ms,
                )
                return result
            except ValidationError as exc:
                raise AIResponseError(
                    "Provider output did not match the required schema."
                ) from exc
        except (
            AIResponseError,
            GeminiInteractionsAPIError,
            GeminiAPIError,
            GroqAPIError,
            httpx.HTTPError,
            TimeoutError,
        ) as exc:
            provider_elapsed_ms = (time.perf_counter() - provider_started) * 1000
            rate_limited = _record_rate_limit(provider, exc)
            if rate_limited:
                logger.warning(
                    "%s returned HTTP 429 after %.1f ms; trying the configured fallback.",
                    provider,
                    provider_elapsed_ms,
                )
            else:
                logger.warning(
                    "%s request failed (%s) after %.1f ms; trying the configured fallback if available.",
                    provider,
                    type(exc).__name__,
                    provider_elapsed_ms,
                )

    raise AIProviderUnavailable(
        "No configured AI provider returned a usable response."
    )


def moderate_message(text: str) -> bool:
    result = generate_text(
        "Classify whether the provided chat message contains harassment, hate, threats, "
        "sexual exploitation, or abusive slurs. Mark promotional spam as abusive too. "
        "Return only the required classification.",
        json.dumps({"text": text}, ensure_ascii=True),
        ModerationResult,
    )
    return not result.abusive


def classify_match_question(question: str) -> QuestionIntent:
    result = generate_text(
        "Classify the user's match question into exactly one allowed intent. "
        "Never answer the question or produce any numbers. Use unsupported if it "
        "does not clearly request score, current over, last ball, or leaderboard.",
        json.dumps(
            {
                "question": question,
                "allowed_intents": [
                    "score",
                    "current_over",
                    "last_ball",
                    "leaderboard",
                    "unsupported",
                ],
            },
            ensure_ascii=True,
        ),
        QuestionClassification,
    )
    return result.intent


def generate_commentary_batch(
    deliveries: list[dict[str, int | str | bool]],
) -> CommentaryBatch:
    result = generate_text(
        "Write one short, energetic cricket commentary line for each supplied "
        "delivery. Use only facts in the delivery data. Do not invent score totals, "
        "players, teams, or match context. Return the exact input sequence numbers.",
        json.dumps({"deliveries": deliveries}, ensure_ascii=True),
        CommentaryBatch,
    )
    expected = [int(delivery["seq"]) for delivery in deliveries]
    actual = [line.seq for line in result.lines]
    lines_by_seq = {line.seq: line for line in result.lines}
    if len(lines_by_seq) != len(actual) or set(lines_by_seq) != set(expected):
        raise AIResponseError(
            "Commentary output sequence mismatch "
            f"(expected {expected}, received {actual})."
        )
    return CommentaryBatch(lines=[lines_by_seq[seq] for seq in expected])
