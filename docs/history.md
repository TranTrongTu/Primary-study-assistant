# What changed since the group project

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
- Made scanned pages, pictures and PDFs in old Vietnamese fonts searchable.
- Reviewed the RAG pipeline twice and fixed what was found, each with a regression test.
