# Paper Summarizer

A web app and API that summarizes research papers. Give it text, a file or a link. It writes a summary with T5-small on your own machine or with DeepSeek over the network, then finds the sentence in the paper that backs each claim.

A small model can't read a long paper. T5 takes in about a page at a time and ignores the rest. This app splits the paper, summarizes every part and picks sentences from the whole of it, which lifts ROUGE-1 from 19.0 to 27.8 on 30 real papers. [The measurement](#how-good-are-the-summaries) has the details and the limits.

There is no hosted instance, so you run it yourself.

## What it does

- **Input:** pasted text, a public web page or PDF link, or a `.pdf`, `.txt`, `.md` or `.rst` file. A PDF needs a text layer: scans are not read.
- **Models:** T5-small, run locally with Hugging Face transformers, or DeepSeek V4.1 Flash, called through [Together AI](https://docs.together.ai/reference/chat-completions).
- **Long papers:** T5 reads 512 tokens at a time, about a page. The app splits a paper at sections and sentences and has T5 summarize each part. It then takes sentences from every stretch of the paper, in order and without repeats, so the last pages get their share of the summary. DeepSeek gets the whole paper in one request. Text over 400,000 characters is refused with an error, not cut.
- **Evidence:** each sentence of the summary is matched to a sentence of the paper. Without a DeepSeek key this counts shared words. With one, DeepSeek picks the quotes, and a quote that is not in the paper word for word is thrown out.
- **Batch:** up to 20 files at once, 16 MB in total. A bad file is reported and the rest go on.
- **Compare papers:** with a DeepSeek key, the model says what your saved papers agree and disagree on. Without one you get each paper's first sentence, the words they share and the words only one of them uses.
- **Export:** a summary with its evidence as TXT, Markdown or PDF, and your whole library as JSON, which can be imported again. PDF exports use a Latin font, so other scripts do not come out.
- **Accounts:** each user signs in and sees only their own summaries. The text of each paper is stored with its summary, so that evidence can quote it.

## Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/gr8monk3ys/paper-summarizer.git
cd paper-summarizer
uv sync --extra local      # leave out "--extra local" to use DeepSeek only
uv run uvicorn paper_summarizer.web.app:app --port 5000
```

Open http://localhost:5000 and create an account. The first T5 summary downloads the weights, about 240 MB. There are no `torch` packages for Macs with an Intel chip, so use DeepSeek there.

For DeepSeek, set `TOGETHER_API_KEY` before you start the app.

<details>
<summary>Settings</summary>

| Variable | Default | What it does |
|---|---|---|
| `TOGETHER_API_KEY` | none | Turns DeepSeek on |
| `DEEPSEEK_MODEL` | `deepseek-ai/DeepSeek-V4.1-Flash` | Together AI's id for the model |
| `DEEPSEEK_TIMEOUT_SECONDS` | `120` | How long to wait for DeepSeek |
| `DEFAULT_MODEL` | `t5-small` | `t5-small` or `deepseek`, used when a request names none |
| `LOCAL_MODELS_ENABLED` | `true`, `false` in production | Allows T5 |
| `SUMMARY_WORKERS` | `4` | Summaries that may run at once; more wait their turn |
| `SECRET_KEY` | random at each start | Signs sessions. Required in production |
| `DATABASE_URL` | `sqlite:///data/paper_summarizer.db` | SQLite or `postgresql+psycopg://...` |
| `REDIS_URL` | none | Sends background jobs to a separate worker |

[.env.example](.env.example) lists the rest.

</details>

<details>
<summary>Docker, PostgreSQL, background jobs and backup</summary>

### With Docker

```bash
echo "TOGETHER_API_KEY=your-key" > .env
docker compose up --build
```

This starts the app, a worker and Redis, with DeepSeek only.

### With PostgreSQL

Set `DATABASE_URL`, `APP_ENV=production` and `SECRET_KEY`, and create the tables before you start the app:

```bash
uv run alembic upgrade head
```

### Background jobs

`POST /api/jobs/summarize` answers at once with a job id. Without `REDIS_URL` the app does the job itself. With it, start a worker:

```bash
uv run arq paper_summarizer.web.worker.WorkerSettings
```

### Backup

```bash
uv run python scripts/backup_db.py --keep 10   # SQLite only
```

</details>

## How good are the summaries?

T5-small was measured on 30 open-access papers: the first 30 research articles, by DOI, that PLOS ONE published in one week of March 2024, leaving out any with an abstract under 100 words or a body under 2,000 ([list](scripts/eval_papers.json)). Each system read the paper without its abstract, and ROUGE counted how many words its summary shares with that abstract. The papers are 3,081 to 15,583 T5 tokens long.

| System | ROUGE-1 | ROUGE-2 | ROUGE-L | Words |
|---|---|---|---|---|
| First 3 sentences of the paper | 20.7 | 5.6 | 12.8 | 69 |
| The start of the paper, cut to the length of T5's summary | 24.1 | 6.6 | 14.2 | 83 |
| T5-small on the first 512 tokens only | 19.0 | 4.6 | 12.2 | 58 |
| **T5-small on the whole paper (this app)** | **27.8** | **8.6** | **16.4** | 83 |

These are mean F1 scores times 100, for five-sentence summaries. The app beats the first three sentences by 7.0 points of ROUGE-1 (95% interval 3.7 to 10.4) and a start of equal length by 3.7 (1.0 to 6.2). It took 23 seconds per paper on a GitHub Actions runner without a GPU. To repeat it:

```bash
uv run --extra local --group eval python scripts/evaluate.py
```

ROUGE counts shared words. It does not check facts, and T5-small is a small model from 2019 that gets some wrong: in one test it turned "two noise meters failed" into "noise meters failed". Check a summary against the evidence before you rely on it.

DeepSeek was not measured. The code follows Together AI's published API and is tested against a local stub that enforces its request and response format, but **the real service has never been called from this version**, because no API key was available.

## API

`/docs` on a running app lists every endpoint and lets you try them. Get a token from `POST /auth/login` and enter it under "Authorize". The main ones:

| Endpoint | What it does |
|---|---|
| `POST /summarize` | Summarize text, a file or a URL |
| `POST /batch` | Summarize several files |
| `POST /api/jobs/summarize`, `GET /api/jobs/{id}` | The same in the background |
| `GET /api/summaries` | List saved summaries |
| `POST /api/summaries/{id}/evidence/generate` | Match claims to the paper |
| `GET /export/{id}?format=txt\|md\|pdf` | Download a summary |
| `POST /api/summaries/synthesize` | Compare papers |
| `GET /api/summaries/export`, `POST /api/summaries/import` | Move your library |
| `GET /health`, `GET /metrics` | Status and Prometheus metrics |

## Links are fetched carefully

A server that opens any link its users type can be tricked into reading its own private network. Here each address is looked up once, refused if it is not public, and connected to as checked, so a redirect or a changed DNS answer does not get around the check. Only ports 80 and 443 are allowed, with limits of 16 MB and 30 seconds. The app connects directly and ignores proxy settings, so links do not work on a network that needs a proxy.

## Tests

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy paper_summarizer/
```

CI also runs the app on PostgreSQL, with a Redis worker, in Docker Compose, and in Chrome at desktop and phone width. A second workflow runs when the model code changes: it uses the real T5 weights and repeats the measurements above.

Not covered by any test: the Prometheus and Grafana files in `ops/` and `railway.toml`.

## License

GPL-3.0. See [LICENSE](LICENSE).
