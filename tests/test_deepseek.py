"""The DeepSeek call, against a stub that enforces Together AI's documented API."""

import json

import pytest

from paper_summarizer.core import deepseek
from paper_summarizer.core.summarizer import ModelType, PaperSummarizer

PAPER = "We test a drug. It cut deaths by 12%. It was cheap. More work is needed."


def test_request_and_response_match_the_documented_api(together):
    summary = PaperSummarizer(ModelType.DEEPSEEK).summarize(PAPER, num_sentences=2)

    assert summary == "We test a drug. It was cheap."
    [request] = together.requests
    assert request["model"] == "deepseek-ai/DeepSeek-V4.1-Flash"
    assert [message["role"] for message in request["messages"]] == ["system", "user"]
    assert request["messages"][1]["content"] == PAPER


def test_json_output_uses_the_documented_response_format(together):
    together.content = '{"consensus": "x"}'
    assert json.loads(deepseek.chat("Reply in json", "hi", json_output=True))
    assert together.requests[0]["response_format"] == {"type": "json_object"}


def test_the_whole_paper_is_sent(together):
    paper = "Filler sentence number one. " * 8000 + "The last page says 42."
    PaperSummarizer(ModelType.DEEPSEEK).summarize(paper)
    assert together.requests[0]["messages"][1]["content"].endswith("says 42.")


def test_bad_key(together, monkeypatch):
    monkeypatch.setenv("TOGETHER_API_KEY", "wrong")
    with pytest.raises(deepseek.ProviderError, match="API key was rejected") as error:
        deepseek.chat("s", "u")
    assert error.value.status_code == 502


@pytest.mark.parametrize(
    "status, message, ours",
    [
        (402, "out of credit", 502),
        (404, "model was not found", 502),
        (429, "rate limit", 503),
        (500, "HTTP 500: forced by the test", 502),
        (503, "overloaded", 503),
        (504, "timed out", 504),
        (529, "overloaded", 503),
    ],
)
def test_documented_errors(together, status, message, ours):
    together.status = status
    with pytest.raises(deepseek.ProviderError, match=message) as error:
        deepseek.chat("s", "u")
    assert error.value.status_code == ours


def test_timeout(together, monkeypatch):
    together.delay = 1.0
    monkeypatch.setenv("DEEPSEEK_TIMEOUT_SECONDS", "0.2")
    with pytest.raises(deepseek.ProviderError, match="within 0.2 seconds") as error:
        deepseek.chat("s", "u")
    assert error.value.status_code == 504


def test_unreachable_service(monkeypatch):
    monkeypatch.setenv("TOGETHER_BASE_URL", "http://127.0.0.1:9/v1")
    with pytest.raises(deepseek.ProviderError, match="could not reach"):
        deepseek.chat("s", "u")


@pytest.mark.parametrize("body", [b"<html>", b"[]", b'{"choices": []}'])
def test_answer_of_the_wrong_shape(together, body):
    together.body = body
    with pytest.raises(deepseek.ProviderError, match="not a chat completion"):
        deepseek.chat("s", "u")


def test_an_answer_that_was_cut_off_is_an_error(together):
    together.finish_reason = "length"
    with pytest.raises(deepseek.ProviderError, match="cut off"):
        deepseek.chat("s", "u")


def test_an_empty_answer_is_an_error(together):
    together.content = "   "
    with pytest.raises(deepseek.ProviderError, match="empty"):
        deepseek.chat("s", "u")


def test_api_reports_the_provider_error(client, auth_headers, together):
    together.status = 429
    response = client.post(
        "/summarize",
        data={"source_type": "text", "text": PAPER, "model_type": "deepseek"},
        headers=auth_headers,
    )
    assert response.status_code == 503
    assert "rate limit" in response.json()["error"]
