"""A running summary must not hold up other requests."""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest
import uvicorn

from paper_summarizer.web.app import create_app
from tests.config import TEST_CONFIG


@contextmanager
def running_app(**overrides):
    """Run the app in a real server, on a free port."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    app = create_app({**TEST_CONFIG, **overrides})
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join()


@pytest.fixture
def base_url():
    with running_app(SUMMARY_WORKERS=2) as url:
        yield url


def sign_up(client):
    token = client.post(
        "/auth/register", json={"email": "a@example.com", "password": "password1"}
    ).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"


@pytest.mark.parametrize("kind", ["text", "file", "batch", "job"])
def test_health_answers_while_a_summary_runs(base_url, together, kind):
    together.delay = 1.5
    text = "One sentence. Two sentences."
    with (
        httpx.Client(base_url=base_url, timeout=30, trust_env=False) as client,
        ThreadPoolExecutor() as pool,
    ):
        sign_up(client)
        requests = {
            "text": lambda: client.post(
                "/summarize",
                data={"source_type": "text", "text": text, "model_type": "deepseek"},
            ),
            "file": lambda: client.post(
                "/summarize",
                data={"source_type": "file", "model_type": "deepseek"},
                files={"file": ("a.txt", text)},
            ),
            "batch": lambda: client.post(
                "/batch",
                data={"model_type": "deepseek"},
                files=[("files[]", ("a.txt", text))],
            ),
            "job": lambda: client.post(
                "/api/jobs/summarize",
                json={"source_type": "text", "text": text, "model_type": "deepseek"},
            ),
        }
        summary = pool.submit(requests[kind])
        while not together.requests:
            time.sleep(0.02)

        start = time.monotonic()
        assert client.get("/health").status_code == 200
        assert time.monotonic() - start < 0.75
        assert summary.result().status_code == 200


def test_other_requests_are_served_when_every_summary_worker_is_busy(
    base_url, together
):
    """More summaries than any thread pool has room for."""
    together.delay = 0.3
    data = {"source_type": "text", "text": "One. Two.", "model_type": "deepseek"}
    with (
        httpx.Client(
            base_url=base_url,
            timeout=60,
            trust_env=False,
            limits=httpx.Limits(max_connections=None),
        ) as client,
        ThreadPoolExecutor(max_workers=60) as pool,
    ):
        sign_up(client)
        summaries = [
            pool.submit(client.post, "/summarize", data=data) for _ in range(50)
        ]
        while len(together.requests) < 2:
            time.sleep(0.02)
        start = time.monotonic()
        assert client.get("/api/summaries").status_code == 200
        assert time.monotonic() - start < 2
        assert not all(summary.done() for summary in summaries)
        assert {summary.result().status_code for summary in summaries} == {200}
