"""Papers longer than T5's 512-token input."""

import importlib.util

import pytest

from paper_summarizer.core import t5
from paper_summarizer.core.summarizer import PaperSummarizer, summarize_long

FACT = "Mortality fell by 37 percent."


class FakeT5:
    """Same interface and same limit as T5. Counts words, and like the real one
    refuses input over its limit. Its "summary" keeps the sentences with numbers."""

    text_limit = 500

    def __init__(self):
        self.calls = []

    def count(self, text):
        return len(text.split())

    def generate(self, texts, max_tokens):
        self.calls.append(texts)
        for text in texts:
            assert self.count(text) <= self.text_limit
        return [self._one(text, max_tokens) for text in texts]

    def _one(self, text, max_tokens):
        sentences = [part.strip() + "." for part in text.split(".") if part.strip()]
        chosen = [s for s in sentences if any(c.isdigit() for c in s)] or sentences[:1]
        return " ".join(" ".join(chosen).split()[:max_tokens])


def paper(filler_sentences: int) -> str:
    return "This sentence is only filler text here. " * filler_sentences + FACT


@pytest.mark.parametrize("filler", [5, 200, 3000, 20000])
def test_a_fact_on_the_last_page_reaches_the_summary(filler):
    model = FakeT5()
    summary = summarize_long(paper(filler), 5, model)
    assert FACT in summary


def test_reading_only_the_first_part_loses_it():
    """The control for the test above: the fact is not near the start."""
    model = FakeT5()
    text = " ".join(paper(200).split()[: model.text_limit])
    assert FACT not in model.generate([text], 200)[0]


@pytest.mark.parametrize("sentences", [1, 2, 5, 20])
def test_sentence_limit(sentences):
    text = " ".join(f"Group {i} improved by {i} percent." for i in range(2000))
    summary = summarize_long(text, sentences, FakeT5())
    assert 1 <= summary.count(".") <= sentences


def test_the_summary_does_not_repeat_itself():
    """The same page five times, then one that is about something else."""

    class Reader(FakeT5):
        def _one(self, text, max_tokens):
            return (
                "Noise fell by the road."
                if "noise" in text
                else "Trees cooled the yard. Children played outside for longer."
            )

    text = " ".join(["Trees grew. " * 200] * 5 + ["The noise was measured. " * 60])
    summary = summarize_long(text, 3, Reader())
    assert "Noise fell by the road." in summary
    assert summary.count("Trees cooled the yard.") == 1


def test_a_sentence_that_hit_the_length_limit_is_left_out():
    class Cut(FakeT5):
        def _one(self, text, max_tokens):
            return "One full sentence. And then it"

    assert summarize_long("Some text.", 5, Cut()) == "One full sentence."


def test_short_text_takes_one_call():
    model = FakeT5()
    summarize_long("Only one short sentence.", 5, model)
    assert len(model.calls) == 1


def test_t5_output_is_tidied():
    assert t5.tidy(" the model works . it is fast , too .") == (
        "The model works. It is fast, too."
    )


def test_missing_local_dependencies_are_explained(monkeypatch):
    monkeypatch.setattr(t5, "is_installed", lambda: False)
    with pytest.raises(ValueError, match="uv sync --extra local"):
        PaperSummarizer().summarize("Some text.")


@pytest.mark.skipif(
    not t5.is_installed() or not importlib.util.find_spec("sentencepiece"),
    reason="needs the `local` extra",
)
def test_real_t5_code_path_with_random_weights(tmp_path, monkeypatch):
    """Runs the real tokenizer and model classes, without downloading weights.

    The weights are random, so the words mean nothing. What this proves is that
    every input we build fits, and that a paper of any length comes out the end.
    """
    import sentencepiece
    from transformers import T5Config, T5ForConditionalGeneration, T5Tokenizer

    (tmp_path / "corpus.txt").write_text((paper(5) + "\n") * 50)
    sentencepiece.SentencePieceTrainer.train(
        input=str(tmp_path / "corpus.txt"),
        model_prefix=str(tmp_path / "spiece"),
        vocab_size=60,
        hard_vocab_limit=False,
        pad_id=0,
        eos_id=1,
        unk_id=2,
        bos_id=-1,
    )
    tokenizer = T5Tokenizer(
        str(tmp_path / "spiece.model"), extra_ids=0, model_max_length=512
    )
    tokenizer.save_pretrained(tmp_path / "model")
    T5ForConditionalGeneration(
        T5Config(
            vocab_size=len(tokenizer) + 8,
            d_model=16,
            d_kv=8,
            d_ff=16,
            num_layers=1,
            num_heads=2,
            decoder_start_token_id=0,
        )
    ).save_pretrained(tmp_path / "model")

    model = t5.T5(str(tmp_path / "model"))
    monkeypatch.setattr(t5, "load", lambda: model)
    assert model.text_limit < 512
    assert summarize_long(paper(300), 3, model) is not None
    with pytest.raises(ValueError, match="takes 512 tokens"):
        model.generate([paper(300)], 20)
