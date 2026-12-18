# Library

> Purpose: what an agent needs before changing this repo. It points at the docs
> that own each topic rather than repeating them.

## Where things are

- What the app does, its stack and local setup: [`README.md`](README.md).
- Every doc, indexed: [`docs/README.md`](docs/README.md). The module map is in [`docs/architecture.md`](docs/architecture.md).
- Tests, the isolation harness and the CI shards: [`docs/testing.md`](docs/testing.md).
- Deploying and verifying a deploy: [`docs/runbooks/deploy.md`](docs/runbooks/deploy.md).
- Decisions: [`docs/adr/`](docs/adr/). Dated history: [`journal/`](journal/).

## Commands

| Task | Command |
| --- | --- |
| Backend lint, types, docs stamps, journal index | `make lint` |
| Frontend lint and types | `cd frontend && npm run lint && npm run type-check` |
| Backend tests with coverage | `make test` (about 17 minutes; CI splits it into 3 shards) |
| Frontend tests | `cd frontend && npm run test:coverage` |
| Local stack (db, migrate, api, worker) | `make up` / `make down` |
| Regenerate the journal index | `make journal-index` |
| What is running in production | `make deploy-status` |

`make lint` does not cover the frontend. Use `npm run type-check`, never `vue-tsc --noEmit`, which skips the spec files.

## Rules

- **The repo is public.** Never put archive content in code, tests, docs, the journal, commits or PRs: no real names, addresses, amounts, policy or customer numbers. Use synthetic values ("Voorbeeld B.V.", "€131,40").
- **Docs carry stamps.** Each `docs/*.md` has a `Status` and a `Last verified` line, and `check_docs` gates them against **committed** history. Re-stamp every doc that covers code you changed, and run `make lint` after committing.
- **Journal.** Add `journal/yymmdd-<title>.md` for meaningful work, then run `make journal-index`. Run it again after every rebase: `journal/README.md` can merge cleanly and still be wrong.
- **Extraction prompt.** A change to the prompt or the schema bumps `PROMPT_VERSION` in `src/library/extraction/extractor.py`, updates its pin in `tests/test_extraction_extractor.py`, and adds a line to `docs/ingestion.md`.
- **Model settings.** Changing any `*_model` setting needs a matching row in `MODEL_PRICING_USD_PER_MTOK` (`src/library/extraction/pricing.py`). Without it the app refuses to start.
- **Runtime files.** A file the app reads at runtime ships only if the `Dockerfile` copies it into the image.

## Shipping

- **Lands by:** pull request. `main` has a ruleset, and a direct push is rejected.
- **Environments:**
  - production: deploys on every push to `main` whose CI `promote` job succeeds. `promote` tags `ghcr.io/johnmathews/library:latest`, and What's Up Docker on the host deploys it within about a minute. A change is live once `/healthz` reports the merge commit.
    Check: `make deploy-status`
