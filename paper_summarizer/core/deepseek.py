"""Client for DeepSeek models served by Together AI's OpenAI-compatible API.

Request, response and error shapes follow
https://docs.together.ai/reference/chat-completions and
https://docs.together.ai/docs/error-codes (read 2026-12-26).
"""

from __future__ import annotations

import os

import httpx

DEFAULT_BASE_URL = "https://api.together.ai/v1"
# DeepSeek-R1 left Together's serverless API on 2026-05-14; this is the current model.
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_OUTPUT_TOKENS = 4096


class ProviderError(ValueError):
    """The model provider could not answer. `status_code` is what our API returns."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


# Status from Together AI -> (what we tell the user, status our API returns).
_ERRORS = {
    401: ("the API key was rejected. Check TOGETHER_API_KEY", 502),
    402: ("the Together AI account is out of credit", 502),
    403: ("this key is not allowed to use the model", 502),
    404: ("the model was not found. Check DEEPSEEK_MODEL", 502),
    429: ("the rate limit was reached. Wait a moment and try again", 503),
    503: ("the service is overloaded. Wait a moment and try again", 503),
    504: ("the request timed out", 504),
    524: ("the request timed out", 504),
    529: ("the model is overloaded. Wait a moment and try again", 503),
}


def is_configured() -> bool:
    """True when an API key is set."""
    return bool(os.getenv("TOGETHER_API_KEY"))


def chat(system: str, user: str, *, json_output: bool = False) -> str:
    """Send one system and one user message and return the assistant's text."""
    api_key = os.getenv("TOGETHER_API_KEY")
    if not api_key:
        raise ProviderError("DeepSeek needs TOGETHER_API_KEY to be set", 400)

    body: dict[str, object] = {
        "model": os.getenv("DEEPSEEK_MODEL") or DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
        "temperature": 0.2,
        # A summary needs no chain of thought, and it would eat into max_tokens.
        "reasoning": {"enabled": False},
    }
    if json_output:
        body["response_format"] = {"type": "json_object"}

    base_url = os.getenv("TOGETHER_BASE_URL") or DEFAULT_BASE_URL
    timeout = float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS") or DEFAULT_TIMEOUT_SECONDS)
    try:
        response = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=body,
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise ProviderError(
            f"DeepSeek call failed: no answer within {timeout:g} seconds", 504
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            f"DeepSeek call failed: could not reach the service ({exc})"
        ) from exc

    if response.status_code != 200:
        reason, status = _ERRORS.get(
            response.status_code,
            (f"HTTP {response.status_code}: {_error_message(response)}", 502),
        )
        raise ProviderError(f"DeepSeek call failed: {reason}", status)

    try:
        choice = response.json()["choices"][0]
        content = choice["message"]["content"]
        finish_reason = choice.get("finish_reason")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderError(
            "DeepSeek call failed: the answer was not a chat completion"
        ) from exc
    if finish_reason == "length":
        raise ProviderError("DeepSeek call failed: the answer was cut off")
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("DeepSeek call failed: the answer was empty")
    return content.strip()


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])[:200]
    except (ValueError, KeyError, TypeError):
        return "no details given"
