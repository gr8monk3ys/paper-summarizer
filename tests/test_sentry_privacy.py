"""What an error report may hold. The whole report is checked, as sent."""

import subprocess
import sys
import textwrap

# Sentry patches the web framework for good, so it runs in its own process.
# The secrets are joined at runtime: Sentry also sends the lines of code near an error.
SCRIPT = """
import json, logging, sys
import sentry_sdk
from fastapi import Request
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport
from sqlmodel import Session

sent = []

class Capture(Transport):
    def capture_envelope(self, envelope):
        sent.extend(item.payload.json for item in envelope.items)

real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(**options, transport=Capture)

from paper_summarizer.web.app import create_app
from paper_summarizer.web.models import User

folder = sys.argv[1]
app = create_app({
    "SENTRY_DSN": "http://key@127.0.0.1:9/1",
    "DATABASE_URL": f"sqlite:///{folder}/test.db",
    "UPLOAD_FOLDER": folder,
    "TESTING": True,
    "RATE_LIMIT_ENABLED": False,
})

def secret(name):
    return "-".join([name, "secret"])

@app.post("/api/boom")
async def boom(request: Request):
    body = await request.body()
    logging.getLogger("paper_summarizer").warning("Failed login for %s", secret("email"))
    raise RuntimeError(f"boom after {len(body)} bytes\\nDETAIL:  Key (email)=({secret('detail')})")

@app.post("/api/duplicate")
def duplicate():
    for _ in range(2):
        with Session(app.state.engine) as session:
            session.add(User(email=secret("row"), hashed_password=secret("hash")))
            session.commit()

with TestClient(app, raise_server_exceptions=False, client=("9.9.9.9", 5)) as client:
    for path in ("/api/boom", "/api/duplicate"):
        response = client.post(
            path + "?token=" + secret("query"),
            headers={
                "Authorization": "Bearer " + secret("bearer"),
                "Cookie": "session=" + secret("cookie"),
                "X-Api-Key": secret("header"),
                "X-Forwarded-For": "8.8.4.4",
                "Referer": "http://testserver/?token=" + secret("referer"),
            },
            json={"text": secret("paper"), "password": secret("password")},
        )
        assert response.status_code == 500, response.status_code

print("SENT" + json.dumps(sent))
"""


def test_error_reports_hold_no_private_data(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(SCRIPT), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    sent = result.stdout.split("SENT", 1)[1]

    # Still useful: which error, where, and on which address
    for useful in ("boom after", "IntegrityError", "/api/boom", "POST"):
        assert useful in sent
    leaked = [
        name
        for name in (
            "bearer cookie header referer query paper password email detail row hash"
        ).split()
        if f"{name}-secret" in sent
    ] + [ip for ip in ("9.9.9.9", "8.8.4.4") if ip in sent]
    assert leaked == []
