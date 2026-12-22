# Operations

## Reliability and cost

- **LLM failures are told apart** (spent quota, rate limit, overload, network, timeout). Retries use exponential backoff with jitter within a time budget; a spent daily quota reaches the user as its own message. A Gemini request that gets no answer within 120 seconds counts as a failure. The next model in the fallback list then takes over.
- **One log line per model request**: provider, feature, model, attempt, outcome, latency and token counts. Never the prompt or the answer, which hold what children wrote.
- **Provider is configuration.** Any OpenAI-compatible API can be selected per task through `MODEL_IN_USE_*` (exercised against Gemini's compatible endpoint only). There is also code for Ollama, not tested with the current version. An embedding model must return 1024 dimensions, the size of the database column.
- **Prometheus metrics** at `GET /metrics`, closed (404) unless `METRICS_TOKEN` is set, then `Authorization: Bearer <token>`. Requests by route template and status, request latency, AI calls by provider, feature, model and outcome, time to an answer, and tokens. Labels hold only known values (route templates, never URLs or users), so the data cannot grow without limit. Counters live in the process and restart at zero, which Prometheus handles; they would need merging across several worker processes.
  - Try it locally: `docker compose --profile monitoring up -d prometheus`, then open http://localhost:9090 (the compose file sets a development token; the setup was not run end to end here, only the endpoint is tested).
  - Useful queries: share of AI calls that failed, `sum by (model, outcome) (rate(llm_calls_total[15m]))`; 95th percentile of requests, `histogram_quantile(0.95, sum by (le, route) (rate(http_request_duration_seconds_bucket[5m])))`; the model that really answers when the first one is out of quota, `sum by (model) (increase(llm_calls_total{operation="chat",outcome="ok"}[1d]))`.

## Health checks

- `GET /health` runs a database query and returns 503 when the database is unreachable. The container `HEALTHCHECK` uses it.
- `GET /ping` (also `HEAD`) answers without touching the database. Render's free tier sleeps after 15 idle minutes, so an external cron job calls `/ping` every 10 minutes. Set Render's Health Check Path to `/ping` too: a check that queries the database would keep Neon from ever suspending and use up its free compute hours.

## Security and abuse limits

| Protection | Default |
|---|---|
| Failed logins | 5 per email per 15 minutes |
| New accounts | 10 per address per hour, 20 per hour for all users together |
| Requests that call a model | 20 per user per 10 minutes, 150 per day |
| Uploads / PDF pages / scanned PDF pages / text per file / prompt length | 10 MB / 30 pages / 10 pages / 150,000 characters / 2000 characters |
| Pages whose pictures are described | 5 per file, only on pages that also have text |
| Stored per account | 100 interactions (deleted ones not counted), 300 notes |
| Accounts per email | One, ignoring upper/lower case; enforced by a unique index, so two sign-ups at the same moment cannot both succeed |

- Passwords are hashed with Argon2 and need at least 8 characters. Data access is scoped to the signed-in user.
- Responses never carry SQL, provider error text or model output from a failed request.
- Queries go through SQLAlchemy with bound parameters. A probe with injection payloads against a local instance found no injection, and one crash on a NUL character, since fixed.
- Dependencies are audited (`pip-audit`, `npm audit`) weekly and when they change; CodeQL and Dependabot are enabled.

Known limits: the rate-limit counters live in memory (one API instance), the frontend's Content-Security-Policy is partial (it does not restrict where scripts load from), and prompt injection through uploaded documents has not been tested.
