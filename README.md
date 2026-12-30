# Dolphin

[![CI](https://github.com/TranTrongTu/Primary-study-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/TranTrongTu/Primary-study-assistant/actions/workflows/ci.yml)

An AI study assistant for Vietnamese primary school pupils (grades 1 to 5). Pupils upload their own lessons (PDFs, photos, text), then chat about them, practise with quizzes and flashcards, and get a daily progress report. Answers are based on the uploaded lessons through Retrieval-Augmented Generation (RAG).

**Live demo:** https://dolphin-edu-ebon.vercel.app (free hosting: the first request after a pause can take about 30 seconds)

![The chat answering a question about an uploaded lesson](docs/images/chat.png)

> **Origin.** Dolphin started as a group coursework project (*Computational Thinking*, Group N9, Class 24TNT1) under the name EduSpark.AI. I continue it as a personal project: evaluation, security, tests, CI and running it as a real deployment. See [what changed](docs/history.md) and [Credits](#credits).

## Results

| Question | Before | After |
|---|---|---|
| Is the right passage among the 5 sent to the model? (32 questions) | 0.84 | 0.91 with better keyword search, **1.00** with the question rewrite the chat uses |
| Does the chat admit that the lesson has no answer? (40 questions) | 10/40 | **35/40**, with no false refusals on 38 answerable questions |
| How many characters of a scanned page are read wrong? (6 lessons) | | **0.03%** on clean pages, **0.08%** on photo-like ones |

These sets are small and made for this project, so the numbers show direction, not precision. Overall answer quality is **not** published: the LLM judge agreed with reviewed labels in only 70% of 20 cases. Methods, limits and failed attempts: [docs/evaluation.md](docs/evaluation.md).

## Features

- **Chat over uploaded lessons**, with hints instead of ready answers, and a plain "your material does not say this" when it does not.
- **Reads difficult files.** Scanned pages, pages in old Vietnamese fonts (`.VnTime`, VNI) and photos are read by a vision model. Pictures and charts next to normal text are described, on up to 5 pages per file.
- **Hybrid search.** Vector and keyword results are merged, and a page named in the question ("bài 2 trang 15") is looked up directly.
- **Quizzes and flashcards** made from the lessons, with explained grading.
- **Voice.** Speak a question or listen to an answer, using the browser's own speech features.
- **Progress.** Login streaks and a written daily assessment.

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

How one chat question is answered:

```mermaid
flowchart TD
    Q["Question + last 3 exchanges"] --> W["LLM rewrites the question"]
    W --> E["Embed the rewritten question"]
    E --> V["Vector search<br/>top 10"]
    W --> K["Keyword search<br/>top 10"]
    V --> R["Reciprocal Rank Fusion<br/>keep the best 5"]
    K --> R
    W --> P["Page named in the question?<br/>its closest chunks"]
    R --> N["Add neighbouring chunks"]
    P --> N
    N --> L["LLM answers the original question<br/>from these chunks and the history"]
    L --> S["Save and return the answer"]
```

| Layer | Stack |
|---|---|
| Frontend | React, Vite, Tailwind CSS (Vercel) |
| Backend | Python, FastAPI, SQLModel / SQLAlchemy async (Docker on Render) |
| Database | PostgreSQL 16 with `pgvector` and `pg_trgm` (Neon) |
| AI | Gemini (answers, vision), Cloudflare Workers AI (embeddings) |

**AI pipeline deep-dive:** [docs/ai-pipeline/README.md](docs/ai-pipeline/README.md) — multimodal ingestion & OCR, hybrid RAG & stitching, prompt architecture & safety, structured post-processing, evaluation benchmarks, LLMOps reliability, and backend/data-model architecture.

## Engineering

- **CI** on every pull request: lint, backend tests with a 70% coverage floor, frontend tests and build, production Docker image build and start, CodeQL.
- **Deployment:** non-root Docker image, pinned dependencies, database migrations on startup, and a smoke test that runs the real flow against the deployed API.
- **AI failures are expected:** quota, rate limit, overload and timeout are told apart, retried within a time budget, then passed to a fallback model.
- **Observability:** Prometheus metrics and one log line per model call with latency and tokens, never the pupil's text.
- **Abuse limits** on logins, sign-ups, AI requests, uploads and storage.

Details: [operations and security](docs/operations.md), [testing, dependencies and migrations](docs/development.md).

**Known limits:** rate-limit counters live in memory (one API instance), prompt injection through uploaded files has not been tested, and the file reading has not been measured on real textbooks.

## Run it locally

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
6. **Start the frontend**, then open http://localhost:5173
   ```sh
   cd frontend
   npm install
   npm run dev
   ```

`DEV_MODE=true` is for local use only: it exposes `/api/dev/wipe-db` and verbose errors. Production must run with `DEV_MODE=false`.

Code: `backend/src` (`routes/`, `services/`, `RAG/`, `core/`), `backend/tests`, `frontend/src`, `evals/`, `scripts/`.

## Credits

Originally built as a coursework project by Group N9, Class 24TNT1:

- Đỗ Lê Phong Phú
- Mai Hoàng Hiệp
- Quách Lê Nhật Huy
- Trần Trọng Tú
- Nguyễn Thanh Tuấn

## License

Distributed under the Apache License 2.0. See [LICENSE](LICENSE).
