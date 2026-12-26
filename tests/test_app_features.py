"""Batch, evidence, export, documentation and migrations, end to end."""

import io

import pypdf
import pytest

from paper_summarizer.web.pdf import build_pdf

PAPER = (
    "We test a new drug in 400 patients. Deaths fell by 12.5 percent. "
    "The drug was cheap to make. More trials are needed."
)


def summarize(client, auth_headers, **data):
    fields = {
        "source_type": "text",
        "text": PAPER,
        "model_type": "deepseek",
        "num_sentences": 4,
        **data,
    }
    response = client.post("/summarize", data=fields, headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


def evidence_for(client, auth_headers, summary_id):
    return client.post(
        f"/api/summaries/{summary_id}/evidence/generate", headers=auth_headers
    ).json()["items"]


class TestBatch:
    def test_good_files_are_kept_and_bad_ones_reported(
        self, client, auth_headers, together
    ):
        files = [
            ("files[]", ("one.txt", PAPER)),
            ("files[]", ("two.pdf", build_pdf([("Two", [PAPER])]))),
            ("files[]", ("fake.pdf", b"not a pdf")),
            ("files[]", ("broken.pdf", b"%PDF-1.4 nothing here")),
            ("files[]", ("notes.docx", b"PK")),
        ]
        data = client.post(
            "/batch",
            data={"model_type": "deepseek", "num_sentences": 2},
            files=files,
            headers=auth_headers,
        ).json()
        assert [item["filename"] for item in data["summaries"]] == [
            "one.txt",
            "two.pdf",
        ]
        failed = {item["filename"]: item["error"] for item in data["failed"]}
        assert failed["fake.pdf"] == "Invalid PDF upload"
        assert "Could not read the PDF" in failed["broken.pdf"]
        assert failed["notes.docx"] == "File type not allowed"

    def test_when_every_file_fails_the_reasons_are_given(self, client, auth_headers):
        response = client.post(
            "/batch",
            data={"model_type": "deepseek"},
            files=[("files[]", ("fake.pdf", b"no"))],
            headers=auth_headers,
        )
        assert response.status_code == 400
        assert "fake.pdf: Invalid PDF upload" in response.json()["error"]


class TestEvidence:
    def test_claims_are_matched_to_the_source_of_pasted_text(
        self, client, auth_headers, together, monkeypatch
    ):
        summary = summarize(client, auth_headers)
        monkeypatch.delenv("TOGETHER_API_KEY")  # word overlap, no model
        items = evidence_for(client, auth_headers, summary["summary_id"])
        assert len(items) == 4
        assert items[1]["claim"] == "Deaths fell by 12.5 percent."
        assert items[1]["evidence"] == '"Deaths fell by 12.5 percent."'
        assert items[1]["location"] == "Sentence 2 of 4"

    def test_running_it_twice_does_not_repeat_claims(
        self, client, auth_headers, together
    ):
        summary = summarize(client, auth_headers)
        evidence_for(client, auth_headers, summary["summary_id"])
        assert len(evidence_for(client, auth_headers, summary["summary_id"])) == 4

    def test_a_quote_the_model_made_up_is_replaced(
        self, client, auth_headers, together
    ):
        summary = summarize(client, auth_headers)
        together.content = (
            '{"items": [{"claim": "Deaths fell by 12.5 percent.",'
            ' "quote": "Deaths fell by a remarkable 99 percent."},'
            ' {"claim": "It was cheap.", "quote": "the drug was  cheap to make."},'
            ' {"claim": "Aliens approve wholeheartedly.", "quote": "Yes."}]}'
        )
        items = evidence_for(client, auth_headers, summary["summary_id"])
        assert [item["evidence"] for item in items] == [
            '"Deaths fell by 12.5 percent."',
            '"the drug was  cheap to make."',
            "No matching passage found in the source.",
        ]


def test_deleting_a_summary_removes_its_rows(app, client, auth_headers, together):
    summary = summarize(client, auth_headers)
    evidence_for(client, auth_headers, summary["summary_id"])
    client.delete(f"/api/summaries/{summary['summary_id']}", headers=auth_headers)
    with app.state.engine.connect() as connection:
        for table in ("summary", "summarysource", "summaryevidence"):
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {table}")
            assert count.scalar() == 0, table


def test_pdf_export_holds_the_whole_text(client, auth_headers):
    """It used to cut every line at 110 characters."""
    text = "A long <paragraph> & more. " * 200 + "The very last words."
    client.post("/api/summaries/import", json=[{"summary": text}], headers=auth_headers)
    [item] = client.get("/api/summaries", headers=auth_headers).json()["items"]
    response = client.get(f"/export/{item['id']}?format=pdf", headers=auth_headers)
    pages = pypdf.PdfReader(io.BytesIO(response.content)).pages
    exported = " ".join(" ".join(page.extract_text() for page in pages).split())
    assert "The very last words." in exported
    assert exported.count("A long <paragraph> & more.") == 200


def test_checkbox_value_keeps_citations(client, auth_headers, together):
    """Browsers send "on" for a ticked box, which used to read as false."""
    summarize(client, auth_headers, text="It works [1].", keep_citations="on")
    summarize(client, auth_headers, text="It works [1].")
    sent = [request["messages"][1]["content"] for request in together.requests]
    assert sent == ["It works [1].", "It works."]


def test_model_alone_picks_its_provider(client, auth_headers, together):
    assert summarize(client, auth_headers)["model_info"] == {
        "type": "deepseek",
        "provider": "together_ai",
    }


def test_models_says_what_can_run(client, monkeypatch):
    monkeypatch.delenv("TOGETHER_API_KEY")
    models = client.get("/models").json()
    assert models["together_ai"][0]["available"] is False


class TestDocsPage:
    def test_it_has_no_inline_script(self, client):
        response = client.get("/docs")
        assert response.status_code == 200
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert (
            "unsafe-inline"
            not in response.headers["content-security-policy"]
            .split("script-src")[1]
            .split(";")[0]
        )
        assert "<script>" not in response.text
        assert 'data-openapi-url="/openapi.json"' in response.text

    def test_bearer_token_can_be_entered(self, client):
        schemes = client.get("/openapi.json").json()["components"]["securitySchemes"]
        assert schemes == {"HTTPBearer": {"type": "http", "scheme": "bearer"}}


@pytest.mark.parametrize("page", ["/", "/library", "/batch", "/settings", "/synthesis"])
def test_each_page_loads_its_script_once(client, page):
    html = client.get(page).text
    scripts = [part.split('"')[0] for part in html.split('<script src="')[1:]]
    assert len(scripts) == len(set(scripts))
