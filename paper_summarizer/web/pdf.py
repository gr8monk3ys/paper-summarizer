"""Build the PDF exports."""

from __future__ import annotations

from html import escape
from io import BytesIO

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer


def build_pdf(sections: list[tuple[str, list[str]]]) -> bytes:
    """Lay out (heading, paragraphs) sections, wrapping lines and pages."""
    styles = getSampleStyleSheet()
    story: list[Flowable] = []
    for heading, paragraphs in sections:
        story.append(Paragraph(escape(heading), styles["Heading1"]))
        for paragraph in paragraphs:
            story.append(Paragraph(escape(paragraph), styles["BodyText"]))
        story.append(Spacer(1, 12))
    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=sections[0][0]).build(story)
    return buffer.getvalue()
