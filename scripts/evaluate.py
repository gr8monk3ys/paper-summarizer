"""Measure summaries of real papers against their abstracts with ROUGE.

The papers are research articles from PLOS ONE, which publishes under CC BY. Each system
gets the body of the paper without its abstract, and is scored against the abstract.

    uv run --extra local --group eval python scripts/evaluate.py

scripts/eval_papers.json lists the papers. Delete it to pick a new sample by the rule in
`select_papers`: nobody chooses papers by hand.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree

import httpx
from rouge_score.rouge_scorer import RougeScorer

from paper_summarizer.core import t5
from paper_summarizer.core.summarizer import PaperSummarizer, summarize_long
from paper_summarizer.core.text import remove_citations, split_sentences, split_to_fit

SEARCH = "https://api.plos.org/search"
ARTICLE = "https://journals.plos.org/plosone/article/file"
PAPERS = Path(__file__).with_name("eval_papers.json")
SAMPLE_SIZE = 30
QUERY = (
    'journal:"PLOS ONE" AND article_type:"Research Article" AND doc_type:full '
    "AND publication_date:[2024-03-04T00:00:00Z TO 2024-03-08T23:59:59Z]"
)
SENTENCES = 5
SKIPPED = {"fig", "table-wrap", "disp-formula", "supplementary-material"}
METRICS = ["rouge1", "rouge2", "rougeL"]

LEAD_3 = "First 3 sentences"
LEAD_SAME = "First words, as many as T5 wrote"
T5_START = "T5-small, first 512 tokens only"
T5_WHOLE = "T5-small, whole paper (what the app does)"


def get(client: httpx.Client, url: str, **params: str | int) -> httpx.Response:
    """GET with retries: never skips a paper silently."""
    for attempt in range(6):
        try:
            response = client.get(url, params=params)
            if response.status_code < 500 and response.status_code != 429:
                return response
        except httpx.TransportError as exc:
            print(f"{url}: {exc!r}")
        time.sleep(2**attempt)
    raise SystemExit(f"{url} did not answer")


def text_of(node: ElementTree.Element) -> str:
    """Text of an element, without tables, figures and formulas."""
    text = node.text or ""
    for child in node:
        text += "" if child.tag in SKIPPED else text_of(child)
        text += child.tail or ""
    return text


def lines_of(node: ElementTree.Element) -> list[str]:
    """Headings (marked with ##) and paragraphs, in order."""
    lines = []
    for child in node:
        if child.tag in ("title", "p"):
            line = " ".join(text_of(child).split())
            lines.append(f"## {line}" if child.tag == "title" else line)
        elif child.tag not in SKIPPED:
            lines += lines_of(child)
    return lines


def load_paper(client: httpx.Client, doi: str) -> tuple[str, str] | None:
    """Return (abstract, body), or None if the article has no full text."""
    response = get(client, ARTICLE, id=doi, type="manuscript")
    if response.status_code != 200:
        return None
    root = ElementTree.fromstring(response.content)
    abstract, body = root.find(".//abstract"), root.find(".//body")
    if abstract is None or body is None:
        return None
    sentences = [line for line in lines_of(abstract) if line[:2] != "##"]
    return " ".join(sentences), "\n".join(lines_of(body))


def select_papers(client: httpx.Client) -> list[dict[str, str]]:
    """Take one week of PLOS ONE, sort by DOI, keep the first 30 research papers."""
    response = get(
        client,
        SEARCH,
        q=QUERY,
        fl="id,title,author",
        sort="id asc",
        rows=100,
        wt="json",
    ).raise_for_status()
    papers = []
    for item in response.json()["response"]["docs"]:
        loaded = load_paper(client, item["id"])
        if not loaded:
            continue
        abstract, body = loaded
        if len(abstract.split()) >= 100 and len(body.split()) >= 2000:
            papers.append(
                {
                    "doi": item["id"],
                    "title": item["title"],
                    "authors": ", ".join(item.get("author", [])),
                    "license": "CC BY 4.0",
                }
            )
        if len(papers) == SAMPLE_SIZE:
            break
    return papers


def interval(differences: list[float]) -> tuple[float, float]:
    """95% bootstrap interval of the mean paired difference."""
    rng = random.Random(0)
    means = sorted(
        mean(rng.choices(differences, k=len(differences))) for _ in range(5000)
    )
    return means[124], means[4874]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("eval_results"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    client = httpx.Client(
        timeout=60, follow_redirects=True, headers={"User-Agent": "paper-summarizer"}
    )
    if not PAPERS.exists():
        PAPERS.write_text(json.dumps(select_papers(client), indent=2) + "\n")
        print(PAPERS.read_text())
    papers = json.loads(PAPERS.read_text())

    model = t5.load()
    scorer = RougeScorer(METRICS, use_stemmer=True)
    scores: dict[str, list[dict[str, float]]] = {}
    outputs = []
    for paper in papers:
        loaded = load_paper(client, paper["doi"])
        if not loaded:
            raise SystemExit(f"{paper['doi']} has no full text any more")
        abstract, body = loaded
        plain = remove_citations(body)
        start = time.monotonic()
        whole = PaperSummarizer().summarize(body, SENTENCES, keep_citations=False)
        seconds = time.monotonic() - start
        first_part = split_to_fit(plain, model.text_limit, model.count)[0]
        prose = "\n".join(line for line in plain.splitlines() if line[:1] != "#")
        summaries = {
            LEAD_3: " ".join(split_sentences(prose)[:3]),
            LEAD_SAME: " ".join(prose.split()[: len(whole.split())]),
            T5_START: summarize_long(first_part, SENTENCES, model),
            T5_WHOLE: whole,
        }
        for name, summary in summaries.items():
            result = scorer.score(abstract, summary)
            scores.setdefault(name, []).append(
                {metric: result[metric].fmeasure for metric in METRICS}
                | {"words": len(summary.split())}
            )
        outputs.append(
            {
                "doi": paper["doi"],
                "body_tokens": model.count(plain),
                "seconds": round(seconds, 1),
                "abstract": abstract,
                "summaries": summaries,
            }
        )
        print(paper["doi"], outputs[-1]["body_tokens"], "tokens", f"{seconds:.0f}s")

    table = [
        f"{len(papers)} papers, ROUGE F1 against the abstract (x100), mean",
        "",
        "| System | ROUGE-1 | ROUGE-2 | ROUGE-L | Words |",
        "|---|---|---|---|---|",
    ]
    for name, rows in scores.items():
        cells = [f"{100 * mean(row[m] for row in rows):.1f}" for m in METRICS]
        words = f"{mean(row['words'] for row in rows):.0f}"
        table.append(f"| {name} | {' | '.join(cells)} | {words} |")
    table += ["", "Whole-paper T5 minus each other system, 95% interval:", ""]
    for name in (LEAD_3, LEAD_SAME, T5_START):
        cells = []
        for metric in METRICS:
            differences = [
                100 * (ours[metric] - theirs[metric])
                for ours, theirs in zip(scores[T5_WHOLE], scores[name], strict=True)
            ]
            low, high = interval(differences)
            cells.append(
                f"{metric} {mean(differences):+.1f} ({low:+.1f} to {high:+.1f})"
            )
        table.append(f"- {name}: {', '.join(cells)}")
    tokens = [item["body_tokens"] for item in outputs]
    seconds = [item["seconds"] for item in outputs]
    table += [
        "",
        f"Papers are {min(tokens)} to {max(tokens)} tokens long, mean {mean(tokens):.0f}. "
        f"T5 took {mean(seconds):.0f} seconds per paper on average.",
    ]
    report = "\n".join(table)
    print(report)
    (args.output / "results.md").write_text(report + "\n")
    (args.output / "outputs.json").write_text(json.dumps(outputs, indent=2) + "\n")


if __name__ == "__main__":
    main()
