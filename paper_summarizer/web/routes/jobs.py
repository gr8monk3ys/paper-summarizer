"""Job and batch management endpoints."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import anyio
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from starlette.concurrency import run_in_threadpool

from paper_summarizer.core.summarizer import PaperSummarizer, ModelType, ModelProvider
from paper_summarizer.core.text import read_document, url_text
from paper_summarizer.web.auth import get_current_user
from paper_summarizer.web.db import get_session
from paper_summarizer.web.deps import _get_settings, _get_engine, _allowed_file
from paper_summarizer.web.models import Job, JobStatus, Summary, User
from paper_summarizer.web.job_helpers import (
    complete_job,
    http_error,
    resolve_summary_options,
)
from paper_summarizer.web.summary_store import save_summary
from paper_summarizer.web.validation import validate_upload, validate_url
from paper_summarizer.web.schemas import (
    BatchFailure,
    BatchSummaryItem,
    BatchSummaryResponse,
    JobCreateResponse,
    JobStatusResponse,
    JobSummaryRequest,
    ModelInfo,
)

logger = logging.getLogger(__name__)

_MAX_BATCH_FILES = 20

router = APIRouter()


def _run_summary_job(
    job_id: str,
    settings: dict[str, Any],
    engine,
    payload: JobSummaryRequest,
    user_id: str,
) -> None:
    with get_session(engine) as session:
        job = session.get(Job, job_id)
        if not job:
            return
        job.status = JobStatus.RUNNING
        session.add(job)
        session.commit()

    try:
        num_sentences, model_type, provider, keep_citations = resolve_summary_options(
            payload, settings
        )

        summarizer = PaperSummarizer(
            model_type=ModelType(model_type),
            provider=ModelProvider(provider),
        )

        if payload.source_type == "url":
            if not payload.url:
                raise ValueError("URL is required")
            validate_url(payload.url)
            source_text = url_text(payload.url)
            title: str | None = payload.url
        elif payload.source_type == "text":
            if not payload.text:
                raise ValueError("Text is required")
            source_text = payload.text
            title = (
                payload.text.strip().splitlines()[0][:80]
                if payload.text.strip()
                else None
            )
        else:
            raise ValueError("Unsupported source type for background jobs")

        summary = summarizer.summarize(source_text, num_sentences, keep_citations)

        summary_record = Summary(
            user_id=user_id,
            title=title,
            source_type=payload.source_type,
            source_value=payload.url if payload.source_type == "url" else None,
            summary=summary,
            model_type=model_type,
            provider=provider,
            num_sentences=num_sentences,
        )
        summary_record = save_summary(engine, summary_record, source_text)

        result_payload = {
            "summary_id": summary_record.id,
            "summary": summary_record.summary,
            "created_at": summary_record.created_at.isoformat(),
        }
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, result_json=json.dumps(result_payload))
    except HTTPException as exc:
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, error=str(exc.detail))
    except (ValueError, OSError, RuntimeError, TypeError) as exc:
        with get_session(engine) as session:
            job = session.get(Job, job_id)
            if job:
                complete_job(session, job, error=str(exc))


@router.post("/api/jobs/summarize", response_model=JobCreateResponse, tags=["jobs"])
async def create_summary_job(
    payload: JobSummaryRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
) -> JobCreateResponse:
    if payload.source_type not in {"url", "text"}:
        raise HTTPException(
            status_code=400, detail="Unsupported source type for background jobs"
        )

    settings = _get_settings(request)
    engine = _get_engine(request)

    job = Job(
        user_id=current_user.id,
        status=JobStatus.QUEUED,
        payload_json=json.dumps(payload.model_dump()),
    )

    def save_job() -> None:
        with get_session(engine) as session:
            session.add(job)
            session.commit()
            session.refresh(job)

    await run_in_threadpool(save_job)

    async def run_here() -> None:
        await anyio.to_thread.run_sync(
            _run_summary_job,
            job.id,
            settings,
            engine,
            payload,
            current_user.id,
            limiter=request.app.state.summary_limiter,
        )

    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        try:
            await redis.enqueue_job("run_summary_job", job.id)
        except Exception:
            logger.exception(
                "Failed to enqueue job %s to Redis, falling back to background task",
                job.id,
            )
            background_tasks.add_task(run_here)
    else:
        background_tasks.add_task(run_here)
    return JobCreateResponse(job_id=job.id, status=job.status)


@router.get("/api/jobs/{job_id}", response_model=JobStatusResponse, tags=["jobs"])
def get_job_status(
    job_id: str, request: Request, current_user: User = Depends(get_current_user)
) -> JobStatusResponse:
    engine = _get_engine(request)
    with get_session(engine) as session:
        job = session.get(Job, job_id)
        if not job or job.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Job not found")
        result = None
        if job.result_json:
            try:
                result = json.loads(job.result_json)
            except json.JSONDecodeError as exc:
                logger.error("Corrupted result_json for job %s", job_id)
                raise HTTPException(
                    status_code=500, detail="Corrupted job result data"
                ) from exc

    return JobStatusResponse(
        job_id=job.id,
        status=job.status,
        created_at=job.created_at,
        completed_at=job.completed_at,
        result=result,
        error=job.error,
    )


@router.post("/batch", response_model=BatchSummaryResponse, tags=["summaries"])
async def process_batch(
    request: Request,
    files: list[UploadFile] | None = File(None, alias="files[]"),
    num_sentences: int | None = Form(None),
    model_type: str | None = Form(None),
    provider: str | None = Form(None),
    keep_citations: bool = Form(False),
    current_user: User = Depends(get_current_user),
) -> BatchSummaryResponse:
    """Summarize several files. One bad file does not stop the others."""
    settings = _get_settings(request)
    engine = _get_engine(request)

    if not files:
        raise HTTPException(status_code=400, detail="No files provided")
    if len(files) > _MAX_BATCH_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Too many files: maximum is {_MAX_BATCH_FILES}, got {len(files)}",
        )
    try:
        options = resolve_summary_options(
            {
                "num_sentences": num_sentences,
                "model_type": model_type,
                "provider": provider,
                "keep_citations": keep_citations,
            },
            settings,
        )
        summarizer = PaperSummarizer(
            model_type=ModelType(options.model_type),
            provider=ModelProvider(options.provider),
        )
    except ValueError as exc:
        raise http_error(exc) from exc

    def summarize_file(filename: str, contents: bytes) -> Summary:
        if not _allowed_file(filename, settings):
            raise ValueError("File type not allowed")
        validate_upload(contents, filename, settings)
        source_text = read_document(filename, contents)
        summary = summarizer.summarize(
            source_text, options.num_sentences, options.keep_citations
        )
        return save_summary(
            engine,
            Summary(
                user_id=current_user.id,
                title=Path(filename).stem,
                source_type="file",
                source_value=filename,
                summary=summary,
                model_type=options.model_type,
                provider=options.provider,
                num_sentences=options.num_sentences,
            ),
            source_text,
        )

    summaries: list[BatchSummaryItem] = []
    failed: list[BatchFailure] = []
    for upload in files:
        filename = Path(upload.filename or "unnamed").name
        try:
            record = await anyio.to_thread.run_sync(
                summarize_file,
                filename,
                await upload.read(),
                limiter=request.app.state.summary_limiter,
            )
        except HTTPException as exc:
            failed.append(BatchFailure(filename=filename, error=str(exc.detail)))
        except ValueError as exc:
            failed.append(BatchFailure(filename=filename, error=str(exc)))
        else:
            summaries.append(
                BatchSummaryItem(
                    filename=filename,
                    summary=record.summary,
                    summary_id=record.id,
                    created_at=record.created_at,
                )
            )

    if not summaries:
        reasons = "; ".join(f"{item.filename}: {item.error}" for item in failed)
        raise HTTPException(
            status_code=400, detail=f"No valid files processed ({reasons})"
        )

    return BatchSummaryResponse(
        summaries=summaries,
        failed=failed,
        model_info=ModelInfo(type=options.model_type, provider=options.provider),
    )
