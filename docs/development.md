# Development

How to run the project is in the [README](../README.md#run-it-locally).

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

## Database migrations

The schema is versioned with Alembic (`backend/migrations/`). The app applies pending migrations on startup, so a deploy needs no manual step. A database that was created before migrations existed is detected and marked as the baseline revision (`0001`) without touching its data.

```sh
# After changing a model: generate, then read the file before committing it
alembic revision --autogenerate -m "describe the change"
alembic upgrade head      # apply locally
alembic downgrade -1      # undo the last migration
```

A test builds a fresh database from the migrations and fails if it differs from the models, so a model change without a migration cannot reach `main`.

## Load test

`load_test/` holds a Locust script. It **wipes the database first** (`/api/dev/wipe-db`), so it only starts against a local server with `DEV_MODE=true`.
