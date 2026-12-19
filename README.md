# Dolphin

[![CI](https://github.com/TranTrongTu/Primary-study-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/TranTrongTu/Primary-study-assistant/actions/workflows/ci.yml)

An AI study assistant for Vietnamese primary school students (grades 1–5). Students upload their own study material (PDFs, images), then chat with it, generate flashcards, take graded exercises and get daily progress assessments. Answers are grounded in the uploaded material using Retrieval-Augmented Generation (RAG).

**Live demo:** https://dolphin-edu-ebon.vercel.app

The frontend runs on Vercel, the API on Render (free tier) and the database on Neon (PostgreSQL, Singapore). The free API instance sleeps when idle, so the first request after a pause can take up to about 30 seconds.

> **Origin.** Dolphin started as a group coursework project (*Computational Thinking*, Group N9, Class 24TNT1) under the name EduSpark.AI. I am continuing it as a personal project: hardening security, adding tests and CI, and operating it as a real deployment. See [Credits](#credits) and [What changed since the group project](#what-changed-since-the-group-project).

## Features

- **Chat over your documents.** Upload PDFs, images or text files; text is extracted (images are captioned by a vision model), chunked and embedded. Questions are answered from the retrieved chunks.
- **Scanned PDFs.** Pages without a text layer (a scan or a photo of a textbook page) are drawn whole and read by the vision model, page by page, at most 10 scanned pages per file. Tesseract can read them on the server instead (below).
- **Voice.** Children can speak a question instead of typing it, and listen to an answer read aloud in Vietnamese. Both use the browser's own speech features (Web Speech API), so they cost no server time or AI quota; in Chrome the recorded speech is sent to Google's speech service. The microphone button is hidden where the browser has no speech recognition (Firefox).
- **Hybrid retrieval.** Vector similarity (pgvector) and keyword similarity (pg_trgm) results are fused with Reciprocal Rank Fusion (RRF).
- **Flashcards and exercises.** LLM-generated flashcards and exercises, with LLM grading and cross-validation of the grading.
- **Progress tracking.** Daily check-ins, login streaks and LLM-written study assessments.

## Architecture

```mermaid
flowchart LR
    B["Browser"]
    subgraph Vercel
        F["Frontend<br/>React + Vite"]
    end
    subgraph Render
        A["API<br/>FastAPI in Docker"]
    end
    subgraph Neon
        D[("PostgreSQL<br/>pgvector + pg_trgm")]
    end
    G["Google Gemini<br/>answers, images, scanned pages"]
    C["Cloudflare Workers AI<br/>embeddings (bge-m3, 1024-d)"]

    B -->|loads the web app| F
    B -->|HTTPS API calls| A
    A --> D
    A --> G
    A --> C
```

Gemini can be swapped for Ollama or any OpenAI-compatible API.

How one chat question is answered:

```mermaid
flowchart TD
    Q["Question + last 3 exchanges"] --> W["LLM rewrites the question"]
    W --> E["Embed the rewritten question"]
    E --> V["Vector search<br/>top 10"]
    W --> K["Keyword search<br/>top 10"]
    V --> R["Reciprocal Rank Fusion<br/>keep the best 5"]
    K --> R
    R --> N["Add neighbouring chunks"]
    N --> L["LLM answers the original question<br/>from these chunks and the history"]
    L --> S["Save and return the answer"]
```

| Layer | Stack |
|---|---|
| Frontend | React, Vite, Tailwind CSS |
| Backend | Python, FastAPI, SQLModel / SQLAlchemy (async), asyncpg |
| Database | PostgreSQL 16 with `pgvector` and `pg_trgm` |
| AI | Gemini (LLM, vision), Cloudflare Workers AI (embeddings) |
| Local infra | Docker Compose |

Backend code lives in `backend/src` (`routes/`, `services/`, `RAG/`, `models_schema/`, `core/`). Tests are in `backend/tests`.

## Evaluation

### Retrieval: does the right passage reach the model?

32 labelled questions over 10 Vietnamese lessons, run through the production search code. The first run showed that keyword search was weak, especially for questions typed without diacritics, which is how many pupils type. Switching to strict word similarity on `unaccent()`-ed text changed this:

| Method | hit@1 before → after | hit@5 before → after | MRR before → after |
|---|---|---|---|
| keyword | 0.41 → 0.69 | 0.78 → 0.94 | 0.55 → 0.79 |
| hybrid (RRF) | 0.66 → 0.75 | 0.84 → 0.91 | 0.74 → 0.82 |

The set is small (one question is 3 percentage points) and has no held-out part, so read the numbers as direction. Method, results and known weaknesses: [evals/retrieval](evals/retrieval/README.md).

```sh
python -m scripts.rag_eval          # needs the database and the embedding API key
```

### Generation: is the answer right and honest?

`scripts/generation_eval.py` sends 111 questions about 14 lessons through the real chat service (query rewriting, retrieval, prompt, model). Besides ordinary questions the set has traps: questions the lesson **cannot answer** (the assistant should say so, not invent) and questions built on a **false premise** (it should correct it). Questions come in normal, child-like and no-diacritics styles.

- The retrieved context is recorded, so a wrong answer is attributed to retrieval or to generation.
- Answers are scored by rules (key facts, evidence in context) and by an LLM judge returning structured output. The judge can be any OpenAI-compatible endpoint, configured in `evals/.env`.
- Cost is bounded: answers and verdicts are cached, `--max-calls` is a hard limit on requests, and the run stops on a spent quota or repeated failures.

**No answer scores are published yet, because the judge did not hold up.** On a sample of 20 answers, labels proposed by a second LLM and then reviewed by the author agreed with the judge on success in 70% of cases (Cohen's kappa 0.40) and on hallucination in 85% (kappa 0.32). The judge marked clear hints as incomplete, passed two answers that should have failed and missed two wrong paragraph references. The labels were not assigned blind and the sample is small, so this is a screening check, not a validation.

```sh
python -m scripts.generation_eval --max-calls 100
python -m scripts.generation_eval --review-sample 20    # export answers for human labels
python -m scripts.generation_eval --agreement           # judge against those labels
```

### Scanned pages: is the text read correctly?

Each of 6 lessons is drawn as a page, once clean and once made to look like a quick phone photo (smaller, tilted, unevenly lit, blurred, noisy), and read by the same code that reads a scanned PDF. Character error rate with `gemini-3.1-flash-lite`: **0.01%** on clean pages and **0.06%** on photo-like ones (about 10,000 characters each).

The pages are printed text drawn by the computer, an easy case: photos of real books, handwriting and tables are not measured. A first run with another model scored 10% on the maths pages; reading the differences showed it was the LaTeX the prompt asks for, not misread text, so the score now ignores that markup. Results: [evals/ocr](evals/ocr/RESULTS.md).

```sh
python -m scripts.ocr_eval --max-calls 12
python -m scripts.ocr_eval --engine tesseract   # no AI calls; needs the Dockerfile's programs
```

**Can the server read the pages itself?** Tesseract 5 (Vietnamese) on the same pages:

| Reader | Clean pages | Photo-like pages |
|---|---|---|
| Gemini (`gemini-3.1-flash-lite`) | 0.01% | 0.06% |
| Tesseract | 1.37% | 57.34% |
| Tesseract after evening out the lighting | 1.71% | 6.27% |

On the photo-like pages Tesseract first skipped most lines, while the words it did read had a high mean confidence, so confidence alone could not have caught it. Dividing out the uneven lighting fixed most of it ([evals/ocr](evals/ocr/RESULTS_TESSERACT.md)). Tesseract is still far less accurate, so the default stays the vision model. `OCR_ENGINE=TESSERACT` reads each page on the server first and asks the model only when the mean word confidence is below `OCR_MIN_CONFIDENCE` (94: clean pages scored 95 to 96, photo-like ones 91 to 93). That threshold comes from 12 drawn pages and needs checking on real photos.

Before chunking, extracted text is cleaned: letters are turned into one Unicode form (NFC), invisible characters and extra spaces are removed, and a header or page number repeated at the top or bottom of most pages is dropped. None of the evaluation lessons changes under this cleaning, so the retrieval results above still hold.

Images are read by Gemini by default. Cloudflare's vision model answers 403 until its license is accepted for the account, and that license excludes people living in the EU.

## Reliability and cost

- **LLM failures are told apart** (spent quota, rate limit, overload, network, timeout). Retries use exponential backoff with jitter within a time budget; a spent daily quota reaches the user as its own message. An optional fallback model can take over.
- **One log line per model request**: provider, feature, model, attempt, outcome, latency and token counts. Never the prompt or the answer, which hold what children wrote.
- **Provider is configuration.** Besides Gemini, Cloudflare and Ollama, any OpenAI-compatible API can be selected per task through `MODEL_IN_USE_*` (exercised against Gemini's compatible endpoint only).
- **Prometheus metrics** at `GET /metrics`, closed (404) unless `METRICS_TOKEN` is set, then `Authorization: Bearer <token>`. Requests by route template and status, request latency, AI calls by provider, feature, model and outcome, time to an answer, and tokens. Labels hold only known values (route templates, never URLs or users), so the data cannot grow without limit. Counters live in the process and restart at zero, which Prometheus handles; they would need merging across several worker processes.
  - Try it locally: `docker compose --profile monitoring up -d prometheus`, then open http://localhost:9090 (the compose file sets a development token; the setup was not run end to end here, only the endpoint is tested).
  - Useful queries: share of AI calls that failed, `sum by (model, outcome) (rate(llm_calls_total[15m]))`; 95th percentile of requests, `histogram_quantile(0.95, sum by (le, route) (rate(http_request_duration_seconds_bucket[5m])))`; the model that really answers when the first one is out of quota, `sum by (model) (increase(llm_calls_total{operation="chat",outcome="ok"}[1d]))`.

## Security and abuse limits

| Protection | Default |
|---|---|
| Failed logins | 5 per email per 15 minutes |
| New accounts | 10 per address per hour, 20 per hour for all users together |
| Requests that call a model | 20 per user per 10 minutes, 150 per day |
| Uploads / PDF pages / scanned PDF pages / text per file / prompt length | 10 MB / 30 pages / 10 pages / 150,000 characters / 2000 characters |
| Stored per account | 100 interactions (deleted ones not counted), 300 notes |
| Accounts per email | One, ignoring upper/lower case; enforced by a unique index, so two sign-ups at the same moment cannot both succeed |

- Passwords are hashed with Argon2 and need at least 8 characters. Data access is scoped to the signed-in user.
- Responses never carry SQL, provider error text or model output from a failed request.
- Queries go through SQLAlchemy with bound parameters. A probe with injection payloads against a local instance found no injection, and one crash on a NUL character, since fixed.
- Dependencies are audited (`pip-audit`, `npm audit`) weekly and when they change; CodeQL and Dependabot are enabled.

Known limits: the rate-limit counters live in memory (one API instance), the frontend's Content-Security-Policy is partial (it does not restrict where scripts load from), and prompt injection through uploaded documents has not been tested.

## Getting started (local)

**Prerequisites:** Git, Node.js (LTS), Docker Desktop, a [Google AI Studio](https://aistudio.google.com/) API key, and a [Cloudflare](https://dash.cloudflare.com/) account (Account ID and an API token with *Workers AI* read/edit permission).

1. **Clone**
   ```sh
   git clone https://github.com/TranTrongTu/Primary-study-assistant.git
   cd Primary-study-assistant
   ```
2. **Database credentials (repo root).** Copy `.env.example` to `.env` and set your own Postgres user, password and database name. Docker Compose reads these.
3. **Backend config.** Copy `backend/.env.example` to `backend/.env`, use the same database credentials in `POSTGRES_URL`, and fill in:
   ```sh
   API_KEYS_GEMINI=...            # comma-separated for multiple keys
   CLOUDFLARE_ACCOUNT_ID=...
   CLOUDFLARE_API_TOKEN=...
   PRIVATE_KEY=...                # python -c "import secrets; print(secrets.token_hex(32))"
   ```
4. **Frontend config.** In `frontend/`, copy `.env.example` to `.env` (`VITE_API_URL=http://localhost:8000/api`). The value must end with `/api`, and it is baked into the bundle at build time, so redeploy after changing it.
5. **Start the backend and database**
   ```sh
   docker compose up --build
   ```
   API docs: http://localhost:8000/docs
6. **Generate the API client and start the frontend** (backend must be running)
   ```sh
   cd frontend
   npm install
   npm run generate:api
   npm run dev
   ```

All secrets and URLs come from environment variables; nothing is hard-coded. `DEV_MODE=true` is for local use only: it exposes `/api/dev/wipe-db` and verbose errors. Production must run with `DEV_MODE=false`.

## Testing

Tests run against a separate `<database>_test` database created automatically by Docker Compose (the test suite refuses to start if it points at the main database, because it drops all tables).

```sh
# from the repository root
python -m pytest backend/tests

# frontend
cd frontend && npm test
```

AI providers are mocked in the tests, so they run without network calls to a model. On every pull request CI runs lint and formatting checks, the backend tests with a 70% coverage floor, the frontend lint, tests and build, and builds and starts the production Docker image.

### Smoke test (deployed API)

The unit tests mock the AI providers, so they cannot show that the keys on the deployed service work. `scripts/smoke_test.py` runs the real flow against any running backend: login, create a conversation, upload a small document and a one-page scanned PDF (read by the vision model), chat about it, generate a quiz, then delete the conversation. It fails if a step returns an error or an empty result (for example a quiz with no questions).

```sh
SMOKE_TEST_EMAIL=... SMOKE_TEST_PASSWORD=... python scripts/smoke_test.py --url https://<backend> --timeout 120
```

Use a dedicated test account: the API has no endpoint to delete a user, so the script refuses to register a new account unless you pass `--allow-auto-register`. The same check can be started from GitHub (Actions, "Smoke test (deployed API)", Run workflow) once the `SMOKE_TEST_EMAIL` and `SMOKE_TEST_PASSWORD` repository secrets are set. It calls the real LLM APIs, so it is manual on purpose and is not a required check. The script's own logic is covered by `backend/tests/unit_tests/test_regressions/test_smoke_test.py` against a mock transport.

## Dependencies and the Docker image

- `requirements.txt` and `requirements-dev.txt` list the direct dependencies. The pinned versions live in `requirements.lock` and `requirements-dev.lock`, which is what the Docker image and CI install.
- After changing either `.txt` file, regenerate the locks with `sh scripts/compile-locks.sh` (needs `uv`). CI fails if the lock files are stale.
- **`orjson` is deliberately not installed.** Four memory-safety advisories (PYSEC-2026-4403 to 4406, published 2026-12-08/10) have no fixed release. The app never imports it; it is only an optional-in-practice dependency of `langsmith` (pulled in by `langchain-core`), and the whole test suite passes without it. The locks therefore leave it out (`--no-emit-package orjson` in `scripts/compile-locks.sh`) and are installed with `pip install --no-deps`, which is safe because they are fully pinned. Once orjson has a fixed release, remove that flag and `--no-deps`. If you turn on LangSmith tracing, check this first.
- The `Dockerfile` has two targets: `runtime` (default; unprivileged user, runtime dependencies only) is what gets deployed, and `dev` (adds debugpy, pytest, locust) is what `docker compose` uses.
- `GET /health` runs a database query and returns 503 when the database is unreachable. The container `HEALTHCHECK` uses it.
- `GET /ping` (also `HEAD`) answers without touching the database. Render's free tier sleeps after 15 idle minutes, so an external cron job calls `/ping` every 10 minutes. Set Render's Health Check Path to `/ping` too: a check that queries the database would keep Neon from ever suspending and use up its free compute hours.

## Database migrations

The schema is versioned with Alembic (`backend/migrations/`). The app applies pending migrations on startup, so a deploy needs no manual step. A database that was created before migrations existed is detected and marked as the baseline revision (`0001`) without touching its data.

```sh
# After changing a model: generate, then read the file before committing it
alembic revision --autogenerate -m "describe the change"
alembic upgrade head      # apply locally
alembic downgrade -1      # undo the last migration
```

A test builds a fresh database from the migrations and fails if it differs from the models, so a model change without a migration cannot reach `main`.

## What changed since the group project

- Moved credentials, database URLs, CORS origins and API URLs into environment configuration.
- Fixed `overwritten_day` being usable in production, which let a user obtain near-permanent login tokens and inflate login streaks.
- Stopped returning raw exception text (SQL, constraint names) in HTTP 500 responses.
- Fixed a missing `user_id` join that let one user's assessment block another's.
- Made grading retry on malformed LLM JSON instead of failing with a 500.
- Separated the test database from the development database.
- Added regression tests for each fix above.
- Replaced `create_all()` at startup with Alembic migrations, including a drift check in CI.
- Added CI with required checks, a hardened non-root Docker image, pinned dependencies and a smoke test of the deployed API.
- Fixed soft-deleted flashcards leaking, reversed chat history and double submission of exercises.
- Built the retrieval and generation evaluations, and fixed keyword search based on the former.
- Made LLM calls resilient and observable, and the model provider configurable.
- Added rate and upload limits, and stopped internal details reaching users.

## Credits

Originally built as a coursework project by Group N9, Class 24TNT1:

- Đỗ Lê Phong Phú
- Mai Hoàng Hiệp
- Quách Lê Nhật Huy
- Trần Trọng Tú
- Nguyễn Thanh Tuấn

## License

Distributed under the Apache License 2.0. See [LICENSE](LICENSE).
