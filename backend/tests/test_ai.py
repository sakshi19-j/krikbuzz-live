from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from groq import APIError as GroqAPIError

from app.ai import (
    AIRateLimitError,
    AIConfigurationError,
    AIProviderUnavailable,
    AIResponseError,
    CommentaryBatch,
    QuestionClassification,
    generate_commentary_batch,
    generate_groq_commentary_batch,
    generate_text,
)
from google.genai._interactions import APIError as GeminiInteractionsAPIError


class RateLimitedGeminiError(GeminiInteractionsAPIError):
    @property
    def status_code(self) -> int:
        return 429


class RateLimitedGroqError(GroqAPIError):
    @property
    def status_code(self) -> int:
        return 429


def test_structured_ai_output_falls_back_to_groq(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")

    def gemini_failure(*args):
        raise AIResponseError("invalid response")

    monkeypatch.setattr("app.ai._call_gemini", gemini_failure)
    monkeypatch.setattr(
        "app.ai._call_groq",
        lambda *args: '{"intent":"score"}',
    )

    result = generate_text("system", "question", QuestionClassification)

    assert result.intent == "score"


def test_gemini_uses_interactions_structured_output(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    create = Mock(return_value=SimpleNamespace(output_text='{"intent":"score"}'))
    client = SimpleNamespace(
        interactions=SimpleNamespace(create=create),
    )
    monkeypatch.setattr("app.ai._gemini_client", lambda _api_key: client)

    result = generate_text("system prompt", "user prompt", QuestionClassification)

    assert result.intent == "score"
    request = create.call_args.kwargs
    assert request["input"] == "user prompt"
    assert request["system_instruction"] == "system prompt"
    assert request["store"] is False
    assert request["timeout"] == 2.0
    assert request["response_format"]["schema"] == QuestionClassification.model_json_schema()


def test_gemini_client_disables_retries_and_uses_bounded_timeout(monkeypatch):
    client = Mock()
    create_client = Mock(return_value=client)
    monkeypatch.setattr("app.ai.genai.Client", create_client)
    from app.ai import _gemini_client

    _gemini_client.cache_clear()
    try:
        assert _gemini_client("test-gemini-key") is client
    finally:
        _gemini_client.cache_clear()

    options = create_client.call_args.kwargs["http_options"]
    assert options.timeout == 2000
    assert options.retry_options.attempts == 1
    assert options.retry_options.http_status_codes == [408]


def test_gemini_interactions_api_error_falls_back_to_groq(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")

    def gemini_failure(*args):
        raise GeminiInteractionsAPIError("Gemini API unavailable", request=None, body=None)

    monkeypatch.setattr("app.ai._call_gemini", gemini_failure)
    monkeypatch.setattr("app.ai._call_groq", lambda *args: '{"intent":"score"}')

    result = generate_text("system", "question", QuestionClassification)

    assert result.intent == "score"


def test_gemini_429_falls_back_and_skips_provider_during_backoff(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr("app.ai._provider_cooldowns", {})
    monkeypatch.setattr("app.ai._provider_rate_limit_counts", {})
    gemini = Mock(
        side_effect=RateLimitedGeminiError(
            "Gemini rate limited",
            request=None,
            body=None,
        )
    )
    groq = Mock(return_value='{"intent":"score"}')
    monkeypatch.setattr("app.ai._call_gemini", gemini)
    monkeypatch.setattr("app.ai._call_groq", groq)

    first = generate_text("system", "question", QuestionClassification)
    second = generate_text("system", "question", QuestionClassification)

    assert first.intent == second.intent == "score"
    assert gemini.call_count == 1
    assert groq.call_count == 2


def test_ai_configuration_and_provider_failures_are_explicit(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(AIConfigurationError):
        generate_text("system", "prompt")

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    def gemini_failure(*args):
        raise AIResponseError("no output")

    monkeypatch.setattr("app.ai._call_gemini", gemini_failure)
    with pytest.raises(AIProviderUnavailable):
        generate_text("system", "prompt")


def test_commentary_batch_requires_exact_delivery_sequence(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        "app.ai._call_groq",
        lambda *args: '{"lines":[{"seq":4,"text":"A clean strike."}]}',
    )

    result = generate_commentary_batch([{"seq": 4, "bat_runs": 4}])

    assert isinstance(result, CommentaryBatch)
    assert result.lines[0].seq == 4

    monkeypatch.setattr(
        "app.ai._call_groq",
        lambda *args: '{"lines":[{"seq":5,"text":"A clean strike."}]}',
    )
    with pytest.raises(AIResponseError, match="sequence"):
        generate_commentary_batch([{"seq": 4, "bat_runs": 4}])


def test_commentary_batch_reorders_valid_lines_to_delivery_sequence(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        "app.ai._call_groq",
        lambda *args: (
            '{"lines":[{"seq":5,"text":"A dot ball."},'
            '{"seq":4,"text":"A boundary."}]}'
        ),
    )

    result = generate_commentary_batch(
        [{"seq": 4, "bat_runs": 4}, {"seq": 5, "bat_runs": 0}]
    )

    assert [(line.seq, line.text) for line in result.lines] == [
        (4, "A boundary."),
        (5, "A dot ball."),
    ]


def test_offline_commentary_uses_strict_groq_json_without_gemini(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "offline-test-key")
    monkeypatch.setattr(
        "app.ai._call_gemini",
        lambda *args: pytest.fail("Offline commentary must not call Gemini."),
    )
    content = (
        '{"lines":[{"seq":4,"text":"A boundary."},'
        '{"seq":5,"text":"A dot ball."}]}'
    )
    create = Mock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=content))
            ]
        )
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    monkeypatch.setattr("app.ai._commentary_groq_client", lambda _key: client)

    result = generate_groq_commentary_batch(
        [{"seq": 4, "bat_runs": 4}, {"seq": 5, "bat_runs": 0}]
    )

    request = create.call_args.kwargs
    assert result.lines[0].seq == 4 and result.lines[1].seq == 5
    assert request["model"] == "openai/gpt-oss-120b"
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["strict"] is True


def test_offline_commentary_reports_redacted_groq_limit_and_retry_time(monkeypatch):
    api_key = "offline-test-key"
    monkeypatch.setenv("GROQ_API_KEY", api_key)
    limit_error = RateLimitedGroqError(
        f"Rate limit reached for {api_key}; please retry in 17s.",
        request=None,
        body=None,
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(side_effect=limit_error))
        )
    )
    monkeypatch.setattr("app.ai._commentary_groq_client", lambda _key: client)

    with pytest.raises(AIRateLimitError) as error:
        generate_groq_commentary_batch([{"seq": 4, "bat_runs": 4}])

    assert error.value.provider == "Groq"
    assert error.value.retry_after_seconds == 17
    assert api_key not in error.value.provider_message
