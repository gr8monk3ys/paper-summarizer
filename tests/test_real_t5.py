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
FACT = "Mortality fell by 37 percent in the treated group."


def test_a_fact_at_the_very_end_reaches_the_summary():
    long_paper = "\n".join([PAPER] * 6 + ["## Final results", FACT])
    model = t5.load()
    assert model.count(long_paper) > 8 * model.text_limit
    summary = PaperSummarizer().summarize(long_paper, 5)
    print(summary)
    assert "37" in summary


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
