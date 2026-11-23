"""structured_call against a fake client injected in place of the real one: no network, no API key."""
import json
from types import SimpleNamespace

import httpx2  # the OpenAI SDK's HTTP layer; only used to build realistic SDK error objects
import openai
import pytest
from pydantic import BaseModel

import openai_client

FAKE_KEY = "sk-test-NEVER-WRITE-THIS-0123456789"
REQUEST = httpx2.Request("POST", "https://api.openai.invalid/v1/chat/completions")


class Reading(BaseModel):
    site: str
    kwh: float


GOOD = '{"site": "Site A", "kwh": 12345.67}'


class FakeRaw:
    """Stands in for the SDK's raw-response wrapper: .text is the HTTP body, .parse() validates."""

    def __init__(self, content: str, schema: type[BaseModel]):
        self.content, self.schema = content, schema

    @property
    def text(self) -> str:
        return json.dumps({
            "id": "chatcmpl-fake", "object": "chat.completion", "model": "fake-model-2026-01-01",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": self.content, "refusal": None}}],
        })

    def parse(self):
        parsed = self.schema.model_validate_json(self.content)  # raises ValidationError like the SDK
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))])


class FakeClient:
    """Each outcome is either an exception to raise or the model's output text."""

    def __init__(self, outcomes: list):
        self.outcomes = list(outcomes)
        self.calls: list[dict] = []
        self.api_key = FAKE_KEY  # like the real client: must never reach the raw file
        self.chat = SimpleNamespace(completions=SimpleNamespace(
            with_raw_response=SimpleNamespace(parse=self._parse)))

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeRaw(outcome, kwargs["response_format"])


def status_error(cls, status: int, code: str | None = None):
    body = {"message": "fake", "type": "fake", "code": code}
    return cls("fake", response=httpx2.Response(status, request=REQUEST), body=body)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Returns (install, sleeps): install(outcomes) injects a FakeClient; sleeps records backoff."""
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(openai_client, "RAW_DIR", tmp_path / "model_calls")
    sleeps: list[float] = []
    monkeypatch.setattr(openai_client.time, "sleep", sleeps.append)

    def install(outcomes):
        c = FakeClient(outcomes)
        monkeypatch.setattr(openai_client, "_CLIENT", c)
        return c
    return install, sleeps


def call(**kw):
    return openai_client.structured_call(model="fake-model", system="Extract readings.",
                                         prompt="Sähkön kulutus 12 345,67 kWh", schema=Reading,
                                         tag="test", **kw)


def test_parsed_output_returned(fake):
    install, sleeps = fake
    c = install([GOOD])
    parsed, text, path = call()
    assert parsed == Reading(site="Site A", kwh=12345.67)
    assert text == GOOD
    assert path.exists()
    assert sleeps == []
    sent = c.calls[0]
    assert sent["model"] == "fake-model"
    assert sent["response_format"] is Reading
    assert sent["messages"] == [{"role": "system", "content": "Extract readings."},
                                {"role": "user", "content": "Sähkön kulutus 12 345,67 kWh"}]
    # None settings are not sent at all: some models reject them
    assert not {"temperature", "seed", "reasoning_effort"} & sent.keys()


def test_optional_settings_sent_when_set(fake):
    install, _ = fake
    c = install([GOOD])
    call(temperature=0.0, seed=7, reasoning_effort="low")
    assert (c.calls[0]["temperature"], c.calls[0]["seed"], c.calls[0]["reasoning_effort"]) == (0.0, 7, "low")


def test_transient_errors_retried_then_succeed(fake):
    install, sleeps = fake
    c = install([openai.APIConnectionError(request=REQUEST),
                 status_error(openai.RateLimitError, 429, "rate_limit_exceeded"),
                 status_error(openai.InternalServerError, 503),
                 GOOD])
    parsed, _, _ = call()
    assert parsed == Reading(site="Site A", kwh=12345.67)
    assert len(c.calls) == 4
    assert sleeps == [15, 30, 60]  # exponential backoff


def test_transient_error_gives_up_after_retries(fake):
    install, sleeps = fake
    c = install([openai.APITimeoutError(request=REQUEST)] * 3)
    with pytest.raises(openai.APITimeoutError):
        call(retries=2)
    assert len(c.calls) == 3
    assert sleeps == [15, 30]


@pytest.mark.parametrize("error", [
    status_error(openai.AuthenticationError, 401, "invalid_api_key"),
    status_error(openai.PermissionDeniedError, 403),
    status_error(openai.BadRequestError, 400, "invalid_json_schema"),
    status_error(openai.UnprocessableEntityError, 422),
    status_error(openai.RateLimitError, 429, "insufficient_quota"),  # billing: waiting won't fix it
], ids=["auth", "permission", "bad_request", "validation", "insufficient_quota"])
def test_non_transient_error_raised_immediately(fake, error):
    install, sleeps = fake
    c = install([error, GOOD])
    with pytest.raises(type(error)):
        call()
    assert len(c.calls) == 1
    assert sleeps == []


def test_raw_file_has_request_and_response_but_not_key(fake):
    install, _ = fake
    install([GOOD])
    _, _, path = call(temperature=0.0, seed=7)
    raw = path.read_text(encoding="utf-8")
    assert FAKE_KEY not in raw
    assert "sk-" not in raw
    record = json.loads(raw)
    assert path.parent == openai_client.RAW_DIR
    assert path.name.startswith("test_") and path.name.endswith("Z.json")
    assert record["model"] == "fake-model"
    assert record["model_version"] == "fake-model-2026-01-01"
    assert record["system_instruction"] == "Extract readings."
    assert record["prompt"] == "Sähkön kulutus 12 345,67 kWh"
    assert record["config"] == {"temperature": 0.0, "seed": 7, "response_format": "Reading"}
    assert record["response"]["choices"][0]["message"]["content"] == GOOD


def test_unparseable_output_returns_none_but_is_saved(fake):
    install, _ = fake
    install(['{"site": "Site A", "kwh": "twelve thousand"}'])
    parsed, text, path = call()
    assert parsed is None
    assert "twelve thousand" in text
    assert "twelve thousand" in path.read_text(encoding="utf-8")
