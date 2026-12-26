"""Arq worker for background summarization jobs."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from arq.connections import RedisSettings
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from paper_summarizer.core.summarizer import ModelProvider, ModelType, PaperSummarizer
from paper_summarizer.core.text import url_text
from paper_summarizer.web.config import load_settings
from paper_summarizer.web.db import create_db_engine, get_session
from paper_summarizer.web.models import Job, JobStatus, Summary
from paper_summarizer.web.job_helpers import complete_job, resolve_summary_options
from paper_summarizer.web.summary_store import save_summary
from paper_summarizer.web.validation import validate_url

logger = logging.getLogger(__name__)


async def run_summary_job(ctx: dict[str, Any], job_id: str) -> None:
    """Run one queued summary. The work blocks, so it gets a thread."""
    await asyncio.to_thread(_process, ctx["engine"], ctx["settings"], job_id)


def _process(engine: Any, settings: dict[str, Any], job_id: str) -> None:
    with get_session(engine) as session:
        job = session.get(Job, job_id)
        if not job or job.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
            return
        job.status = JobStatus.RUNNING
        session.add(job)
        session.commit()
        try:
            payload = json.loads(job.payload_json)
        except json.JSONDecodeError:
            logger.error("Corrupted payload_json for job %s", job_id)
            complete_job(session, job, error="Corrupted job payload data")
            return

    try:
        source_type = payload.get("source_type")
        num_sentences, model_type, provider, keep_citations = resolve_summary_options(
            payload, settings
        )

        summarizer = PaperSummarizer(
            model_type=ModelType(model_type),
            provider=ModelProvider(provider),
        )

        if source_type == "url":
            url = payload.get("url")
            if not url:
                raise ValueError("URL is required")
            validate_url(url)
            source_text = url_text(url)
            title = url
            source_value = url
        elif source_type == "text":
            text = payload.get("text")
            if not text:
                raise ValueError("Text is required")
            source_text = text
            title = text.strip().splitlines()[0][:80] if text.strip() else None
            source_value = None
        else:
            raise ValueError("Unsupported source type for background jobs")

        summary = summarizer.summarize(source_text, num_sentences, keep_citations)

        summary_record = Summary(
            user_id=job.user_id,
            title=title,
            source_type=source_type,
            source_value=source_value,
            summary=summary,
            model_type=model_type,
            provider=provider,
            num_sentences=num_sentences,
        )

        summary_record = save_summary(engine, summary_record, source_text)
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                result_payload = json.dumps(
                    {
                        "summary_id": summary_record.id,
                        "summary": summary_record.summary,
                        "created_at": summary_record.created_at.isoformat(),
                    }
                )
                complete_job(session, job, result_json=result_payload)
    except (ValueError, KeyError, TypeError) as exc:
        logger.error("Job %s failed: %s", job_id, exc)
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, error=str(exc))
    except HTTPException as exc:
        logger.error(
            "Job %s failed with HTTP %s: %s", job_id, exc.status_code, exc.detail
        )
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, error=str(exc.detail))
    except (SQLAlchemyError, OSError, RuntimeError) as exc:
        logger.exception("Job %s failed unexpectedly", job_id)
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, error=str(exc))


async def startup(ctx: dict[str, Any]) -> None:
    settings = load_settings()
    engine = create_db_engine(settings["DATABASE_URL"])
    ctx["settings"] = settings
    ctx["engine"] = engine


async def shutdown(ctx: dict[str, Any]) -> None:
    ctx.clear()


class WorkerSettings:
    functions = [run_summary_job]
    # Without this arq looks for Redis on localhost, whatever REDIS_URL says.
    redis_settings = RedisSettings.from_dsn(
        os.getenv("REDIS_URL") or "redis://localhost:6379/0"
    )
    on_startup = startup
    on_shutdown = shutdown
    cron_jobs: list[Any] = []
    # T5 on a long paper takes minutes on a CPU; arq's default limit is five.
    job_timeout = 1800
    max_jobs = 2
