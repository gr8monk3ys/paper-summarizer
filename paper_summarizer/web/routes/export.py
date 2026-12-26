"""PDF and file export endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from sqlmodel import select

from paper_summarizer.web.auth import get_current_user
from paper_summarizer.web.db import get_session
from paper_summarizer.web.deps import _get_engine
from paper_summarizer.web.models import Summary, SummaryEvidence, User
from paper_summarizer.web.pdf import build_pdf

router = APIRouter()


@router.get(
    "/export/{summary_id}", response_class=PlainTextResponse, tags=["summaries"]
)
def export_summary(
    summary_id: str,
    request: Request,
    format: str = "txt",
    current_user: User = Depends(get_current_user),
) -> Response:
    engine = _get_engine(request)
    with get_session(engine) as session:
        row = session.get(Summary, summary_id)
        if not row or row.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Summary not found")
        evidence = session.exec(
            select(SummaryEvidence).where(SummaryEvidence.summary_id == summary_id)
        ).all()

    if format == "md":
        markdown = f"# Summary\n\n{row.summary}\n\n## Evidence\n"
        if evidence:
            markdown += "\n".join(
                [f"- **{item.claim}**: {item.evidence}" for item in evidence]
            )
        else:
            markdown += "No evidence items."
        filename = f"summary_{summary_id}.md"
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        return PlainTextResponse(markdown, headers=headers)

    if format == "pdf":
        claims = [f"{item.claim}: {item.evidence}" for item in evidence]
        content = build_pdf(
            [
                ("Summary", row.summary.splitlines()),
                ("Evidence", claims or ["No evidence items."]),
            ]
        )
        headers = {
            "Content-Disposition": f'attachment; filename="summary_{summary_id}.pdf"'
        }
        return Response(content, media_type="application/pdf", headers=headers)

    filename = f"summary_{summary_id}.txt"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return PlainTextResponse(row.summary, headers=headers)
