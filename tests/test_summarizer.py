"""Unit tests for the PaperSummarizer class. The model itself is replaced."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from paper_summarizer.core.fetch import Page
from paper_summarizer.core.summarizer import ModelProvider, ModelType, PaperSummarizer
from paper_summarizer.core.text import MAX_CHARS, remove_citations
from tests.config import TEST_DATA

SUMMARY = TEST_DATA["sample_summary"].strip()


class TestPaperSummarizer:
    """Test cases for PaperSummarizer class."""

    @pytest.fixture
    def seen(self):
        """Replace DeepSeek with a stub, and collect the texts it is sent."""
        texts = []

        def chat(system, user, **kwargs):
            texts.append(user)
            return SUMMARY

        with patch("paper_summarizer.core.summarizer.deepseek.chat", chat):
            yield texts

    @pytest.fixture
    def summarizer(self, seen):
        return PaperSummarizer(ModelType.DEEPSEEK)

    def test_initialization(self):
        summarizer = PaperSummarizer(ModelType.T5_SMALL, ModelProvider.LOCAL)
        assert summarizer.model_type == ModelType.T5_SMALL
        assert summarizer.provider == ModelProvider.LOCAL

    def test_provider_follows_from_the_model(self):
        summarizer = PaperSummarizer(ModelType.DEEPSEEK)
        assert summarizer.provider == ModelProvider.TOGETHER_AI

    def test_old_model_name_still_works(self):
        assert ModelType("deepseek-r1") is ModelType.DEEPSEEK

    @pytest.mark.parametrize(
        "model, provider",
        [
            (ModelType.T5_SMALL, ModelProvider.TOGETHER_AI),
            (ModelType.DEEPSEEK, ModelProvider.LOCAL),
        ],
    )
    def test_model_on_a_provider_that_does_not_have_it(self, model, provider):
        with pytest.raises(ValueError, match="runs on"):
            PaperSummarizer(model, provider)

    def test_summarize_with_deepseek(self, summarizer, seen):
        assert summarizer.summarize(TEST_DATA["sample_text"], 3) == SUMMARY
        assert seen == [TEST_DATA["sample_text"]]

    def test_summarize_from_url(self, summarizer, seen):
        page = Page(b"<p>The paper has a long first paragraph.</p>", "text/html", "")
        with patch("paper_summarizer.core.text.fetch", return_value=page):
            assert summarizer.summarize_from_url(TEST_DATA["sample_url"]) == SUMMARY
        assert seen == ["The paper has a long first paragraph."]

    def test_summarize_from_file(self, summarizer, seen, test_file):
        assert summarizer.summarize_from_file(str(test_file)) == SUMMARY
        assert seen == [TEST_DATA["sample_text"]]

    def test_citation_handling(self, summarizer, seen):
        with_citations = TEST_DATA["text_with_citations"]
        without_citations = TEST_DATA["text_without_citations"]
        assert remove_citations(with_citations) == without_citations

        summarizer.summarize(with_citations, keep_citations=True)
        summarizer.summarize(with_citations, keep_citations=False)
        assert seen == [with_citations, without_citations]

    def test_batch_processing(self, summarizer, test_files):
        summaries = [summarizer.summarize_from_file(str(file)) for file in test_files]
        assert summaries == [SUMMARY] * len(test_files)

    def test_error_handling(self, summarizer):
        with pytest.raises(FileNotFoundError, match="File not found"):
            summarizer.summarize_from_file("nonexistent_file.txt")
        with (
            tempfile.NamedTemporaryFile(suffix=".xyz") as temp_file,
            pytest.raises(ValueError, match="Unsupported file format"),
        ):
            summarizer.summarize_from_file(temp_file.name)
        with pytest.raises(ValueError, match="Input text is empty"):
            summarizer.summarize("")

    def test_text_over_the_limit_is_refused_not_cut(self, summarizer, seen):
        with pytest.raises(ValueError, match="too long"):
            summarizer.summarize("a" * (MAX_CHARS + 1))
        assert seen == []

    def test_missing_api_key(self, monkeypatch):
        monkeypatch.delenv("TOGETHER_API_KEY")
        with pytest.raises(ValueError, match="TOGETHER_API_KEY"):
            PaperSummarizer(ModelType.DEEPSEEK)

    def test_damaged_pdf_is_an_error_not_a_crash(self, summarizer, tmp_path: Path):
        path = tmp_path / "broken.pdf"
        path.write_bytes(b"%PDF-1.4 this is not a real document")
        with pytest.raises(ValueError, match="PDF"):
            summarizer.summarize_from_file(str(path))
