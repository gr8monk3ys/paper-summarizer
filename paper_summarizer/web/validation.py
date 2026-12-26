"""Validation helpers for uploads and URLs."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from paper_summarizer.core.fetch import check_url, resolve_public


def validate_upload(contents: bytes, filename: str, settings: dict[str, Any]) -> None:
    if len(contents) > settings["MAX_CONTENT_LENGTH"]:
        raise HTTPException(status_code=413, detail="File too large")

    extension = filename.rsplit(".", 1)[1].lower()
    if extension == "pdf":
        if not contents.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Invalid PDF upload")
    else:
        try:
            contents.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400, detail="File must be UTF-8 text"
            ) from exc


def validate_url(url: str) -> None:
    """Refuse a bad URL early, with a 400.

    The download checks every hop again: see paper_summarizer.core.fetch.
    """
    try:
        parsed = check_url(url)
        resolve_public(parsed.host, parsed.port or 443)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
