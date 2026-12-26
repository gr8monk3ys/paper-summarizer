"""Save and delete summaries together with the rows that belong to them."""

from __future__ import annotations

from typing import Any

from sqlmodel import col, delete

from paper_summarizer.web.db import get_session
from paper_summarizer.web.models import Summary, SummaryEvidence, SummarySource


def save_summary(engine: Any, record: Summary, source_text: str) -> Summary:
    """Save a summary and the text it was made from."""
    # PostgreSQL text columns cannot hold NUL characters, which some PDFs contain.
    source_text = source_text.replace("\x00", "")
    record.summary = record.summary.replace("\x00", "")
    record.title = record.title and record.title.replace("\x00", "")
    with get_session(engine) as session:
        session.add(record)
        session.flush()
        session.add(SummarySource(summary_id=record.id, text=source_text))
        session.commit()
        session.refresh(record)
    return record


def delete_summaries(session: Any, summary_ids: list[str]) -> None:
    """Delete summaries with their evidence and source text. The caller commits."""
    for model in (SummaryEvidence, SummarySource):
        session.exec(delete(model).where(col(model.summary_id).in_(summary_ids)))
    session.exec(delete(Summary).where(col(Summary.id).in_(summary_ids)))
