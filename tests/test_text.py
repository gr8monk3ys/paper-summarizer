"""Reading documents, stripping citations and splitting long text."""

import re

import pytest

from paper_summarizer.core.fetch import Page
from paper_summarizer.core.text import (
    page_text,
    read_document,
    remove_citations,
    split_sections,
    split_sentences,
    split_to_fit,
)
from paper_summarizer.web.pdf import build_pdf


def count_words(text: str) -> int:
    return len(text.split())


def test_pdf_text_covers_every_page():
    paragraphs = [f"Paragraph {i} talks about topic {i}. " * 8 for i in range(60)]
    pdf = build_pdf([("Paper", paragraphs)])
    text = read_document("paper.pdf", pdf)
    assert "Paragraph 0 " in text
    assert "Paragraph 59 " in text


def test_html_page_keeps_the_article_and_drops_the_menu():
    html = (
        "<nav><p>Menu item that is not part of the paper</p></nav><article><h2>Results"
        "</h2><p>The drug cut deaths by <b>12%</b>.</p><p>Short one.</p></article>"
    )
    page = Page(html.encode(), "text/html; charset=utf-8", "utf-8")
    assert page_text(page) == "Results\nThe drug cut deaths by 12%.\nShort one."


def test_plain_text_page_is_left_alone():
    page = Page("Größe < 5 cm.\nEnd.".encode("latin-1"), "text/plain", "latin-1")
    assert page_text(page) == "Größe < 5 cm.\nEnd."


@pytest.mark.parametrize(
    "text, expected",
    [
        ("It works [1], as shown [2, 3] and [4-6].", "It works, as shown and."),
        ("It works (Smith et al., 2020; Lee and Kim, 2021a).", "It works."),
        ("It was introduced by Vaswani (2017) and is fast.", "It was introduced by Vaswani and is fast."),
        # The old pattern deleted everything before "et al.".
        (
            "We train on a large corpus and follow the setup of Smith et al. to compare.",
            "We train on a large corpus and follow the setup of Smith et al. to compare.",
        ),
        ("Costs fell (from 10 to 5, a halving).", "Costs fell (from 10 to 5, a halving)."),
    ],
)  # fmt: skip
def test_remove_citations_keeps_the_sentence(text, expected):
    assert remove_citations(text) == expected


def test_sentences():
    text = (
        "Smith et al. Found it (Fig. 2). It fell to 0.5 mg. J. Doe agreed, e.g. Here."
    )
    assert split_sentences(text) == [
        "Smith et al. Found it (Fig. 2).",
        "It fell to 0.5 mg.",
        "J. Doe agreed, e.g. Here.",
    ]


def test_sections_start_at_headings():
    text = "Title\n1 Introduction\nWe study x. It is\nhard.\n2. Methods\nWe use summa-\nries."
    assert split_sections(text) == [
        ["Title"],
        ["1 Introduction.", "We study x.", "It is hard."],
        ["2. Methods.", "We use summaries."],
    ]


def test_parts_fit_and_nothing_is_lost():
    sentences = [f"Sentence {i} has exactly seven words." for i in range(500)]
    table = " ".join(f"cell{i}" for i in range(300))
    text = "\n".join(sentences[:250] + [table] + ["Discussion"] + sentences[250:])
    parts = split_to_fit(text, 50, count_words)
    assert max(count_words(part) for part in parts) <= 50
    assert re.findall(r"\w+", " ".join(parts)) == re.findall(r"\w+", text)
    # A new section starts a new part.
    assert any(part.startswith("Discussion.") for part in parts)
