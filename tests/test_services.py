"""Migrations, PostgreSQL and the Redis worker.

PostgreSQL and Redis are real servers. Set TEST_POSTGRES_URL and TEST_REDIS_URL to run
those tests, as CI does. The database is wiped.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlmodel import SQLModel, text

from paper_summarizer.web.app import create_app
from paper_summarizer.web.db import create_db_engine
from tests.config import TEST_CONFIG
from tests.test_app_features import PAPER, evidence_for, summarize

ROOT = Path(__file__).parent.parent
POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "")
REDIS_URL = os.getenv("TEST_REDIS_URL", "")
needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="needs PostgreSQL")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="needs Redis")


def migrate(url: str, target: str = "head", command: str = "upgrade") -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", command, target],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": url},
        check=True,
    )


@pytest.fixture(
    params=["sqlite", pytest.param("postgres", marks=needs_postgres)],
)
def database_url(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path}/migrated.db"
    with create_db_engine(POSTGRES_URL).begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    return POSTGRES_URL


def test_migrations_build_the_tables_the_code_uses(database_url):
    migrate(database_url)
    tables = inspect(create_db_engine(database_url))
    for table in SQLModel.metadata.sorted_tables:
        columns = {column["name"] for column in tables.get_columns(table.name)}
        assert columns == {column.name for column in table.columns}, table.name
    migrate(database_url, "base", "downgrade")


def test_app_on_a_migrated_database(database_url, together):
    migrate(database_url)
    app = create_app(
        {
            **TEST_CONFIG,
            "TESTING": False,
            "AUTO_CREATE_DB": False,
            "DATABASE_URL": database_url,
        }
    )
    with TestClient(app) as client:
        token = client.post(
            "/auth/register", json={"email": "a@example.com", "password": "password1"}
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        # NUL characters come out of some PDFs, and PostgreSQL refuses them.
        summary_id = summarize(client, headers, text=PAPER + "\x00")["summary_id"]
        assert evidence_for(client, headers, summary_id)
        assert client.get("/api/storage", headers=headers).json()["usedBytes"] > 0
        assert client.get("/api/analytics", headers=headers).status_code == 200
        deleted = client.delete(f"/api/summaries/{summary_id}", headers=headers)
        assert deleted.status_code == 200


@needs_redis
def test_a_queued_job_is_done_by_the_worker(tmp_path, together):
    database_url = f"sqlite:///{tmp_path}/jobs.db"
    settings = {
        **TEST_CONFIG,
        "TESTING": False,
        "DATABASE_URL": database_url,
        "REDIS_URL": REDIS_URL,
    }
    with TestClient(create_app(settings)) as client:
        token = client.post(
            "/auth/register", json={"email": "a@example.com", "password": "password1"}
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        job = client.post(
            "/api/jobs/summarize",
            json={"source_type": "text", "text": PAPER, "model_type": "deepseek"},
            headers=headers,
        ).json()
        url = f"/api/jobs/{job['job_id']}"
        assert client.get(url, headers=headers).json()["status"] == "queued"

        subprocess.run(
            [sys.executable, "-m", "arq", "--burst", "paper_summarizer.web.worker.WorkerSettings"],
            cwd=ROOT,
            env={**os.environ, "DATABASE_URL": database_url, "REDIS_URL": REDIS_URL},
            check=True,
            timeout=60,
        )  # fmt: skip
        done = client.get(url, headers=headers).json()
        assert done["status"] == "complete"
        assert done["result"]["summary"]
