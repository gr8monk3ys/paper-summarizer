"""A local stand-in for Together AI's chat completions endpoint.

It enforces the request shape in https://docs.together.ai/reference/chat-completions
and answers with the documented response and error shapes. It is not a model: the
"summary" is made of sentences copied from the request.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = "stub-key"
MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"
_ALLOWED = {
    "model": str,
    "messages": list,
    "max_tokens": int,
    "temperature": (int, float),
    "reasoning": dict,
    "response_format": dict,
}


class Stub:
    """What the stub was sent, and how it should behave."""

    def __init__(self) -> None:
        self.url = ""
        self.requests: list[dict] = []
        self.status = 200
        self.delay = 0.0
        self.body: bytes | None = None
        self.content: str | None = None
        self.finish_reason = "stop"


def _problem(path: str, headers, body) -> tuple[int, str] | None:
    """Return the error the real API documents for a bad request."""
    if path != "/v1/chat/completions":
        return 404, f"no route {path}"
    if headers.get("Authorization") != f"Bearer {API_KEY}":
        return 401, "Invalid API key provided"
    if not isinstance(body, dict):
        return 400, "body is not a JSON object"
    for name, value in body.items():
        if name not in _ALLOWED:
            return 400, f"unknown field {name}"
        if not isinstance(value, _ALLOWED[name]):
            return 400, f"wrong type for {name}"
    if body.get("model") != MODEL:
        return 404, f"Unable to access model {body.get('model')}"
    if not body.get("messages"):
        return 400, "messages is required"
    for message in body["messages"]:
        if set(message) != {"role", "content"} or message["role"] not in {
            "system",
            "user",
            "assistant",
        }:
            return 400, "bad message"
    return None


def _answer(body: dict) -> str:
    user = body["messages"][-1]["content"]
    if body.get("response_format") == {"type": "json_object"}:
        if user.startswith("SUMMARY:"):
            summary, paper = user.removeprefix("SUMMARY:\n").split("\n\nPAPER:\n", 1)
            claims = re.split(r"(?<=\.)\s+", summary)
            return json.dumps(
                {
                    "items": [
                        {"claim": c, "quote": c if c in paper else ""} for c in claims
                    ]
                }
            )
        return json.dumps(
            {
                "consensus": "Both papers [1], [2] report gains.",
                "disagreements": ["Cost."],
            }
        )
    asked = re.search(r"exactly (\d+)", body["messages"][0]["content"])
    wanted = int(asked[1]) if asked else 1
    sentences = re.split(r"(?<=\.)\s+", " ".join(user.split()))
    step = max(1, len(sentences) // wanted)
    return " ".join(sentences[::step][:wanted])


@contextmanager
def running_stub() -> Iterator[Stub]:
    """Run the stub on a free port."""
    stub = Stub()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            body = json.loads(raw)
            stub.requests.append(body)
            time.sleep(stub.delay)
            problem = _problem(self.path, self.headers, body)
            if stub.status != 200:
                problem = stub.status, "forced by the test"
            if problem:
                status, message = problem
                answer = {
                    "error": {
                        "message": message,
                        "type": "invalid_request_error",
                        "param": None,
                        "code": None,
                    }
                }
            else:
                status = 200
                content = _answer(body) if stub.content is None else stub.content
                answer = {
                    "id": "stub-1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": body["model"],
                    "prompt": [],
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": stub.finish_reason,
                            "message": {"role": "assistant", "content": content},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1,
                        "completion_tokens": 1,
                        "total_tokens": 2,
                    },
                }
            payload = stub.body or json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the timeout test hangs up first

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stub.url = f"http://127.0.0.1:{server.server_port}/v1"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
