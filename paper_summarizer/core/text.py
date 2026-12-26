"""Get plain text out of files and pages, and split it to fit a model."""

from __future__ import annotations

import re
from collections.abc import Callable
from io import BytesIO
from pathlib import PurePath

from paper_summarizer.core.fetch import Page, fetch

# Longer input is refused with an error, never cut short.
MAX_CHARS = 400_000

_ABBREVIATION = re.compile(
    r"(?:\b(?:al|Fig|Figs|Eq|Eqs|Sec|Ref|Refs|Tab|vs|cf|ca|etc|Dr|Prof|No|approx)"
    r"|\b(?:e\.g|i\.e)|\b[A-Z])\.$"
)
_HEADING = re.compile(
    r"^(?:#{1,6}\s+\S.*"
    r"|(?:\d{1,2}(?:\.\d{1,2})*\.?|[IVX]{1,5}\.)\s+[A-Z][^.!?]{1,80}"
    r"|(?:abstract|introduction|background|related work|methods?|materials and methods"
    r"|results?|discussion|results and discussion|limitations|conclusions?|references"
    r"|acknowledge?ments|appendix.{0,40}))\s*:?$",
    re.IGNORECASE,
)


def read_document(filename: str, contents: bytes) -> str:
    """Return the text of an uploaded .pdf, .txt, .md or .rst file."""
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".pdf":
        return _pdf_text(contents)
    if suffix in {".txt", ".md", ".rst"}:
        try:
            return contents.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("File must be UTF-8 text") from exc
    raise ValueError(f"Unsupported file format: {suffix or filename}")


def url_text(url: str) -> str:
    """Download a public URL and return its text."""
    return page_text(fetch(url))


def page_text(page: Page) -> str:
    """Return the text of a downloaded PDF, HTML or plain-text page."""
    if "pdf" in page.content_type or page.content.startswith(b"%PDF"):
        return _pdf_text(page.content)
    try:
        markup = page.content.decode(page.encoding, errors="replace")
    except LookupError:
        markup = page.content.decode("utf-8", errors="replace")
    if "html" not in page.content_type and "<" not in markup[:200]:
        return markup
    return _html_text(markup)


def _pdf_text(contents: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        pages = [page.extract_text() for page in PdfReader(BytesIO(contents)).pages]
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Could not read the PDF: {exc}") from exc
    text = "\n\n".join(page for page in pages if page and page.strip())
    if not text:
        raise ValueError("Could not extract text from PDF (is it a scan?)")
    return text


def _html_text(markup: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup.find_all(
        ["script", "style", "nav", "header", "footer", "aside", "form"]
    ):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    root = soup.find("article") or soup.find("main") or soup.find(role="main") or soup
    names = ["h1", "h2", "h3", "h4", "p", "li"]
    # Innermost blocks only, or a paragraph inside a list item would count twice.
    blocks = [block for block in root.find_all(names) if not block.find(names)]
    text = "\n".join(" ".join(block.get_text().split()) for block in blocks)
    everything = root.get_text(separator="\n", strip=True)
    # Some pages put their text in plain <div>s.
    return text if len(text) > len(everything) / 2 else everything


def remove_citations(text: str) -> str:
    """Remove citation markers and leave the words around them alone."""
    name = r"[A-Z][\w'’-]+"
    year = r"(?:19|20)\d{2}[a-z]?"
    # [1], [1, 2], [3-5]
    text = re.sub(r"\s?\[\d[\d,;\s–-]*\]", "", text)
    # (Smith, 2020), (Smith et al., 2020; Jones and Lee, 2021a)
    text = re.sub(
        rf"\s?\((?=[^()]*[A-Za-z])[^()]{{1,200}}?,\s*{year}[^()]{{0,200}}\)", "", text
    )
    # "Smith et al. (2020) showed" -> "showed"
    text = re.sub(rf"(?:{name}\s+)?{name}\s+et al\.\s*\({year}\)\s*", "", text)
    # "introduced by Vaswani (2017)" -> "introduced by Vaswani"
    text = re.sub(rf"({name})\s*\({year}\)", r"\1", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def split_sentences(text: str) -> list[str]:
    """Split a passage into sentences, keeping 'et al.' and 'Fig.' whole."""
    sentences: list[str] = []
    for piece in re.split(
        r"(?<=[.!?])\s+(?=[\"'“(\[]?[A-Z0-9])", " ".join(text.split())
    ):
        if sentences and _ABBREVIATION.search(sentences[-1]):
            sentences[-1] += f" {piece}"
        elif piece:
            sentences.append(piece)
    return sentences


def split_sections(text: str) -> list[list[str]]:
    """Split a paper into sections, each a list of sentences."""
    # PDFs break words across lines: "summa-\nrization".
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    sections: list[list[str]] = []
    heading: list[str] = []
    body: list[str] = []

    def flush() -> None:
        section = heading + split_sentences("\n".join(body))
        if section:
            sections.append(section)

    for line in text.splitlines():
        line = line.strip()
        if _HEADING.match(line):
            flush()
            heading, body = [line.rstrip(".:") + "."], []
        else:
            body.append(line)
    flush()
    return sections


def split_to_fit(text: str, limit: int, count: Callable[[str], int]) -> list[str]:
    """Split text into parts of at most `limit` tokens, as `count` counts them.

    Parts end at a sentence, and at a section when the part is already half full.
    Nothing is dropped: joined together, the parts hold every word.
    """
    parts: list[str] = []
    current: list[str] = []
    used = 0

    def flush() -> None:
        nonlocal current, used
        if current:
            parts.append(" ".join(current))
        current, used = [], 0

    for section in split_sections(text):
        if used > limit // 2:
            flush()
        for sentence in section:
            for piece in _pieces(sentence, limit, count):
                size = count(piece)
                if used + size > limit:
                    flush()
                current.append(piece)
                used += size
    flush()
    return parts


def _pieces(sentence: str, limit: int, count: Callable[[str], int]) -> list[str]:
    """Halve a sentence (a table or a formula, usually) until each piece fits."""
    if count(sentence) <= limit:
        return [sentence]
    words = sentence.split()
    half = len(words) // 2
    if half:
        halves = [" ".join(words[:half]), " ".join(words[half:])]
    else:
        halves = [sentence[: len(sentence) // 2], sentence[len(sentence) // 2 :]]
    return [piece for part in halves for piece in _pieces(part, limit, count)]
