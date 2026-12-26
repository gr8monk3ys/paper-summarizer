"""Shared helpers for background summary jobs."""

from __future__ import annotations

from datetime import datetime, timezone
from collections.abc import Mapping
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from paper_summarizer.core.summarizer import (
    PROVIDER_OF,
    ModelProvider,
    ModelType,
)
from paper_summarizer.web.models import Job, JobStatus

_MAX_ERROR_LENGTH = 500


def complete_job(
    session: Session,
    job: Job,
    result_json: str | None = None,
    error: str | None = None,
) -> None:
    """Set a job to its terminal state (COMPLETE or FAILED)."""
    if error is not None:
        job.status = JobStatus.FAILED
        job.error = error[:_MAX_ERROR_LENGTH]
    else:
        job.status = JobStatus.COMPLETE
        job.result_json = result_json
    job.completed_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()


class SummaryOptions(NamedTuple):
    """How to summarize, with defaults filled in."""

    num_sentences: int
    model_type: str
    provider: str
    keep_citations: bool


def resolve_summary_options(payload: Any, settings: dict[str, Any]) -> SummaryOptions:
    """Fill in defaults and check the options. Raises ValueError."""
    if not isinstance(payload, Mapping):
        payload = payload.model_dump()
    num_sentences = payload.get("num_sentences") or settings["DEFAULT_NUM_SENTENCES"]
    model_type = ModelType(payload.get("model_type") or settings["DEFAULT_MODEL"])
    provider = payload.get("provider") or PROVIDER_OF[model_type].value

    if provider == ModelProvider.LOCAL.value and not settings.get(
        "LOCAL_MODELS_ENABLED", True
    ):
        raise ValueError("Local models are disabled")

    if not settings["MIN_SENTENCES"] <= num_sentences <= settings["MAX_SENTENCES"]:
        raise ValueError(
            f"Number of sentences must be between {settings['MIN_SENTENCES']} "
            f"and {settings['MAX_SENTENCES']}"
        )

    return SummaryOptions(
        num_sentences,
        model_type.value,
        provider,
        bool(payload.get("keep_citations")),
    )


def http_error(exc: ValueError) -> HTTPException:
    """Turn a failed summary into a response: 400, or the provider's own status."""
    return HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc))
