"""The real T5-small weights, through the running app.

Downloads about 240 MB from Hugging Face, so it runs only with RUN_REAL_T5=1.
"""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from paper_summarizer.core import t5
from paper_summarizer.core.fetch import fetch
from paper_summarizer.core.summarizer import PaperSummarizer
from tests.test_responsive import running_app, sign_up

pytestmark = pytest.mark.skipif(
    not os.getenv("RUN_REAL_T5"), reason="set RUN_REAL_T5=1 to download the weights"
)
PAPER = Path(__file__).with_name("sample_paper.md").read_text()
LAST_PAGE = """
## Second study: noise

We also placed noise meters in all 24 yards. Noise at the fence came mostly from the
road. Planted yards were 6 decibels quieter than the others. The noise meters recorded
sound every minute during the school day. Teachers said that the quieter yards were
easier to supervise. Noise fell most in yards where the trees stood between the road and
the playground. Two noise meters failed in the first winter and were replaced. The noise
study was paid for by the regional road office, which had no say in the results.
"""


def test_the_last_page_reaches_the_summary():
    """Noise comes up only on the last page of a paper nine times T5's input limit."""
    long_paper = "\n".join([PAPER] * 5 + [LAST_PAGE])
    model = t5.load()
    assert "noise" not in PAPER.lower()
    assert model.count(long_paper) > 7 * model.text_limit
    summary = PaperSummarizer().summarize(long_paper, 5)
    print(summary)
    assert "noise" in summary.lower()


def test_health_answers_while_t5_works():
    with (
        running_app() as url,
        httpx.Client(base_url=url, timeout=600, trust_env=False) as client,
        ThreadPoolExecutor() as pool,
    ):
        sign_up(client)
        summary = pool.submit(
            client.post,
            "/summarize",
            data={"source_type": "text", "text": "\n".join([PAPER] * 10)},
        )
        waits = []
        while not summary.done():
            start = time.monotonic()
            assert client.get("/health").status_code == 200
            waits.append(time.monotonic() - start)
            time.sleep(0.1)
        assert summary.result().status_code == 200
        print(
            f"{len(waits)} health checks during one summary, slowest {max(waits):.2f}s"
        )
        assert len(waits) > 5
        assert max(waits) < 1


def test_a_real_https_page_with_a_redirect_can_be_fetched():
    """Certificates are checked against the name, although we connect to an address."""
    page = fetch("http://arxiv.org/abs/1706.03762")
    assert b"Attention Is All You Need" in page.content
