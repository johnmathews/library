# Deployment

**Status:** active. **Last updated:** 2026-12-25 (§1.5.7: the demo reset runs at 08:07 UTC, by day). Before that, 2026-12-23 (§1.7.3: Dependabot proposes only 3.13 digest refreshes for the `python` base image). Earlier the same day (§1.1.2, §1.2 step 7 and §1.7: the consume folder is now the inbox folder, its archive `processed-documents`). Before that, 2026-12-06 (§1.2 step 3: `LIBRARY_ANTHROPIC_BASE_URL`, the optional LLM gateway URL). Earlier the same day (§1.6: 0094's idle timeout joins 0090's `jit = off` among the settings to redo after a restore; §1.7: a migration waits at most 5 s for a lock, #287). Before that, 2026-12-05 (the daily cap is set by `library demo setup` once, then only in the database; the `household_budget` skip with `"period": "day"`). Before that, 2026-12-05 (§1.5.7: the steps to switch the public demo on and off and to remove it, and the cross-site refusal; §1.7.5: the demo household is reset with `library demo reset`; §1.2 step 3: `households.daily_ai_cap_usd`, the daily AI cap; earlier the same day, §1.5.7: the demo's three settings; §1.5.6, the isolation probe needs the HTTPS origin; §1.5.4, the terms and privacy notice are optional; §1.1.1, the order for taking the system URL out of an existing api's environment). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, §1.5.7's reset time read against `jobs.py`, with `tests/test_demo_reset.py` passing. Before that, 2026-12-23 — method: partial, the §1.7.3 sentence read against `.github/dependabot.yml` and the Dockerfile's two `3.13` stages. Earlier the same day, partial, the inbox settings and default folders read against `config.py` and `docker-compose.yml`, with `tests/test_config.py` passing; the host's own compose file is not yet switched. Before that, 2026-12-06 — method: partial, the `LIBRARY_ANTHROPIC_BASE_URL` bullet read against `config.py` and `llm/metering.py`, with `tests/test_llm_base_url.py` green. Earlier the same day, partial, the two #287 sentences read against `migrations/env.py` (`MIGRATION_LOCK_TIMEOUT`) and migration 0094, with `tests/test_db_timeouts.py` seen red without each and green with it. Before that, 2026-12-05 — method: partial, the daily-cap bullet and the skip reasons read against `demo/setup.py` (refuses an existing demo household) and `metering.HouseholdBudgetExhausted.skip_detail`; before that, 2026-12-05: partial, the daily-cap bullet read against `llm/metering.py` (`reserve_in`, `HouseholdBudgetExhausted.skip_detail`), `models.py` and `demo/setup.py` (`DAILY_AI_CAP_USD`), with `tests/test_llm_metering.py` passing; §1.5.7's steps against `cli.py`'s `demo` commands, `demo/setup.py`, `jobs.py` (`demo_reset`), `api/demo.py` (the `sec-fetch-site` check) and `config.py` (`get_settings` is cached, so a changed flag needs the containers recreated), with `tests/test_demo_setup.py` and `tests/test_demo_login.py` passing; earlier the same day §1.5.7's settings table against `config.py` and `demo/accounts.py`, and §1.5.6, §1.5.4 and §1.1.1 to §1.1.3 as recorded in this file's history. The rest carries its earlier verification forward.

How to run Library in production: a single `docker compose up` on any
Docker host. The walkthrough targets the intended home — a Debian LXC on
Proxmox — but nothing below is Proxmox-specific.

## 1.1 What you are deploying

Four long-running containers plus two one-shot jobs, defined in the
repository's single `docker-compose.yml` (it is production-shaped:
restart policies, healthchecks and memory limits are already in it):

| Service | Image | Role |
|---------|-------|------|
| `db` | `pgvector/pgvector:pg17` (pinned) | Metadata, full-text search, **chunk embeddings (pgvector)**, users/sessions, job queue |
| `embedder` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.7` | Local bge-m3 embeddings for semantic Ask ([ask.md](ask.md)); downloads the model (~2 GB) into `embedder_cache` on first start |
| `db-roles` | same as `db` | Gives the two runtime database roles their login and password (§1.1.1), exits; `migrate` waits for it |
| `migrate` | built from `Dockerfile` | Runs `alembic upgrade head` as the owner role, exits; the others wait for it |
| `api` | same image | FastAPI: `/api`, `/mcp`, `/healthz`, and the built web app at `/` |
| `worker` | same image | OCR, Claude extraction, thumbnails, embedding, inbox watcher, email poller |

> **Naming note — read this if you're looking for the frontend.** There
> is no frontend container, no separate REST container, and no separate
> MCP container. The `api` service (deployed on the home server as
> **`library-webserver`**, following that stack's `paperless-webserver`
> convention) serves all three on one port: the compiled Vue app as
> static files, the REST API under `/api`, and the MCP server under
> `/mcp`. "Webserver" names the role — the HTTP-facing half of the app,
> beside `worker` and `db` — not the protocol list. Rationale in
> [architecture.md](architecture.md) §1.1 and §1.3 below (same-origin
> cookies, no CORS, one versioned artifact).

One image serves api and worker; the frontend is compiled into it (see
1.3). Three named volumes hold all state: `pgdata` (Postgres),
`library_data` (`/data`: each household's content-addressed originals and
derived artifacts, under `/data/households/<h>/`),
and `embedder_cache` (the downloaded bge-m3 model). Memory limits in the
compose file (api 512m, worker 2g for OCR peaks, db 1g, embedder 6g for
bge-m3 — a large batch OOM-kills it below that) total ~9.5 GB: **size the
LXC at 8 GB RAM or more** (the embedder is the dominant cost). If you don't
need semantic Ask you can omit the `embedder` service and set
`LIBRARY_EMBEDDING_ENABLED=false` to stay at ~4 GB.

### 1.1.1 Database roles

The api and worker do not connect as the database owner. Three roles share
the cluster:

| Role | Used by | What it may do |
|------|---------|----------------|
| `library` | `migrate`, `db-roles`, backups | Owns every table and runs migrations. It is the image's `POSTGRES_USER`, so it is the cluster's bootstrap superuser, and that cannot be reassigned |
| `library_app` | `api`, `worker`, the CLI's household commands (`LIBRARY_DATABASE_URL`) | Not a superuser, no `BYPASSRLS`. Reads and writes every table, uses every sequence, and may `ANALYZE` the tables the money views read. It cannot `TRUNCATE`, create or alter tables, or write `alembic_version` |
| `library_system` | `worker`, the CLI's operator commands (`LIBRARY_SYSTEM_DATABASE_URL`), never the `api` | The same privileges plus `BYPASSRLS`, for work that must see every household. The worker's periodic tasks connect with it, and so does the query each household job makes for its document's household before it runs. So do the CLI's operator commands: accounts, the whole-corpus backfills and sweeps, and `eval-extractions` ([architecture.md §1.5.2](architecture.md)). Unset, it is `LIBRARY_DATABASE_URL` |

Row-level security never applies to a superuser or a `BYPASSRLS` role, so
any per-household policy needs the api and worker on `library_app`.

The api never uses `library_system` ([ADR 0002](adr/0002-api-holds-no-system-role.md)).
What it reads across households, the operator's AI-spend and storage pages,
goes through `SECURITY DEFINER` functions on the app role
([architecture.md §1.5.3](architecture.md)). It ignores
`LIBRARY_SYSTEM_DATABASE_URL`, and logs a warning at startup when it is set
and differs from `LIBRARY_DATABASE_URL`: take it out of the api's
environment, and keep the `library_system` password out of it too, since a
process holding the password can connect as that role itself. An env file
that both containers load must therefore not carry it.
`docker-compose.yml` sets the URL to an empty string for the `api` service,
which also overrides any value in `.env`. On a host that already hands the
api the URL, deploy an image that includes this first, then take the URL and
password out of the api's environment: an older image refuses to start
without a distinct system URL, so the other order takes the api down.

**Who creates what.**

1. Migration `0045` creates both roles when they are missing, without a
   login, and enforces their attributes. It grants `CONNECT`, schema
   `USAGE`, `SELECT, INSERT, UPDATE, DELETE` on every table and view,
   `USAGE, SELECT` on every sequence, and `MAINTAIN` on the money tables.
   Default privileges give both roles the same rights on tables and
   sequences the owner creates later. The grants are issued as whoever runs
   the migration, never `FOR ROLE`. Its downgrade revokes the grants and
   leaves the roles, because roles belong to the whole cluster and another
   database may use them. The migration has to run as a role that may
   create a `BYPASSRLS` role, which in practice means a superuser.
2. The `db-roles` one-shot runs [`docker/db-roles.sql`](../docker/db-roles.sql)
   with `psql` as the owner on every `docker compose up`. It creates the
   roles if the migration has not yet, then sets `LOGIN` and the passwords
   from `DB_APP_ROLE_PASSWORD` and `DB_SYSTEM_ROLE_PASSWORD`.

A one-shot, not a `/docker-entrypoint-initdb.d` script, because init
scripts run only when the data directory is empty. An existing `pgdata`
volume would never get the logins, and its api and worker would fail to
connect after the upgrade. The one-shot is idempotent, works on fresh and
existing volumes, and keeps the environment the single source of the
passwords: change one and the next `up` applies it.

**Settings.**

| Variable | Read by | Compose default | When unset |
|----------|---------|-----------------|------------|
| `LIBRARY_DATABASE_URL` | api, worker, CLI | `library_app:library_app@db` | The app default, `library:library@db` |
| `LIBRARY_SYSTEM_DATABASE_URL` | worker, CLI (the api ignores it) | `library_system:library_system@db` for the worker, empty for the api | Falls back to `LIBRARY_DATABASE_URL` |
| `LIBRARY_MIGRATE_DATABASE_URL` | `migrate` (`migrations/env.py`) | `library:library@db` | Falls back to `LIBRARY_DATABASE_URL` |
| `DB_APP_ROLE_PASSWORD` | `db-roles` | `library_app` | Required by `db-roles` |
| `DB_SYSTEM_ROLE_PASSWORD` | `db-roles` | `library_system` | Required by `db-roles` |

The two password variables carry no `LIBRARY_` prefix because the app
never reads them; only `db-roles` does. The defaults are development
values, like `library:library`. To change a password, set the password
variable and the matching URL in `.env` together. The URLs are not built
from the password variables, so a password containing URL-reserved
characters must be percent-encoded in the URL. Compose passes `.env` to
every app container, so an owner URL written there also reaches the api
and worker. A deployment that wants the owner's password kept from them
sets `LIBRARY_MIGRATE_DATABASE_URL` in the `migrate` service's own
`environment:` instead.

**The worker needs both URLs; the api needs only the first.** A worker
given only `LIBRARY_DATABASE_URL` runs its system work as that one role, and
refuses to start that way: one role cannot both be bound by row-level
security and bypass it (§1.1.3). Set `LIBRARY_DATABASE_URL` to `library_app`
for both, and `LIBRARY_SYSTEM_DATABASE_URL` to `library_system` for the
worker and the CLI. Migrations still fall back to `LIBRARY_DATABASE_URL`
when `LIBRARY_MIGRATE_DATABASE_URL` is unset, which works only if that is
the owner. `/healthz` reports which kind of role the api connected as
(§1.4.1).

### 1.1.3 The database role check at startup

Every household table has row-level security
([architecture.md §1.5.3](architecture.md)), and it binds only a role that is
neither a superuser nor `BYPASSRLS`. So the api and the worker check the
roles once, at startup, before serving a request or taking a job. The worker
checks both; the api checks only `LIBRARY_DATABASE_URL`, because it never
uses the system role:

| URL | Must be | If not |
|-----|---------|---------|
| `LIBRARY_DATABASE_URL` | not a superuser, not `BYPASSRLS` | every request would see every household's data |
| `LIBRARY_SYSTEM_DATABASE_URL` (or `LIBRARY_DATABASE_URL` when unset), worker only | `BYPASSRLS` | the work that spans households, such as purging deleted documents and the periodic sweeps, would find no rows and silently do nothing |

If either is wrong, or the database cannot be reached within 5 seconds to
ask, the process logs why and exits instead of starting. The message names
the variable to change, for example:

```text
Library cannot start: LIBRARY_DATABASE_URL connects as a superuser. Row-level
security does not apply to a superuser, so every household would see every
other household's documents. Point LIBRARY_DATABASE_URL at the library_app
role (docs/deployment.md §1.1.1, §1.1.3).
```

Under compose, `restart: unless-stopped` then restarts the container, and
it starts as soon as the URLs are right and the database answers.

The operator's CLI commands that work across households (`library user ...`,
`library household ...` and the others that run on the system role) run on
the system URL, and check it the same way before they touch anything: on a role
without `BYPASSRLS` they stop with the same message, instead of finding no
household and doing nothing. Run them in the worker container
(`docker compose exec worker library ...`), the only one given the system URL.
In the api container they stop with a message that names the worker. The
evaluation commands (`eval-extractions`, `eval-disclosure`, `eval-recall`)
run there too: they record their AI spend, which belongs to no household, on
the system role.

**Before upgrading an instance that still runs as the owner**, give it the
two roles first (§1.1.1, and §1.7.2 point 6 for the live instance): set
both URLs, deploy, and confirm `/healthz` reports
`"db_role":{"super":false,"bypassrls":false}`. Only then deploy the image
that brings row-level security. An image with row-level security on an
instance still connecting as `library` will not start.

**Development only:** `LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK=true` turns the
refusal into a warning, for a local `make dev` against one database role.
Never set it in a deployment. With it, an app connecting as a superuser
sees every household's data and logs only a warning.

### 1.1.2 Which household the folder and the mailbox file into

The inbox folder and the email mailbox each file into one household:

| Variable | Default | Read by |
|----------|---------|---------|
| `LIBRARY_INBOX_HOUSEHOLD_ID` | `1` | The inbox watcher in the `worker` |
| `LIBRARY_EMAIL_HOUSEHOLD_ID` | `1` | The email poll in the `worker`, while `LIBRARY_EMAIL_ADDRESS` is unset; after that, only which household is the operator's for `LIBRARY_EMAIL_ALLOWED_SENDERS` and `LIBRARY_EMAIL_DEFAULT_OWNER` |

`LIBRARY_CONSUME_HOUSEHOLD_ID`, the folder's old name, still works
([ingestion.md](ingestion.md), "Inbox folder").

Household 1 is the instance's first household, and a deployment with one
household leaves both unset. Two settings rather than one because the two
channels are independent: the folder and the mailbox may belong to
different households. The mailbox routes by address once
`LIBRARY_EMAIL_ADDRESS` is set (§1.7.7): each message goes to the household
whose address it was delivered to, and `LIBRARY_EMAIL_HOUSEHOLD_ID` no longer
picks where mail is filed. An id that is not a household, or a household
being erased, stops the channel and says so in the worker log (§1.8, and
[ingestion.md](ingestion.md), "Inbox folder" and "Email-in"); a file for
such a household while the watcher runs is moved to `failed/` with the
reason.

The CLI's household commands (`import paperless`, `label-archive`,
`recipients`, `eval-disclosure`, `eval-recall`) take `--household <id>`
instead, also default 1.

## 1.2 Fresh-machine walkthrough (Proxmox LXC)

1. **Container.** Create a Debian 12/13 LXC — 4 vCPU, **8 GB RAM or more**
   (matching §1.1; the bge-m3 embedder needs ~3 GB resident but its
   `mem_limit` is 6 GB, and 4 GB is enough only with
   `LIBRARY_EMBEDDING_ENABLED=false` and no `embedder` service), 32 GB+
   disk (documents live here; size for your archive). Docker-in-LXC
   needs nesting: set **Options → Features → nesting=1** (and
   `keyctl=1` for an unprivileged container). An unprivileged LXC with
   nesting is the recommended shape.
2. **Docker.** Inside the container, install Docker Engine + the compose
   plugin per [docs.docker.com/engine/install/debian](https://docs.docker.com/engine/install/debian/).
3. **Clone and configure:**

   ```console
   git clone https://github.com/johnmathews/library.git /opt/library
   cd /opt/library
   cp .env.example .env
   ```

   Edit `.env`. The minimum for a useful production instance:
   - `LIBRARY_ANTHROPIC_API_KEY` — without it everything works except
     Claude metadata extraction (documents stay searchable by OCR text).
     Set an organisation spend limit for the key in the Anthropic Console too,
     as a backstop to the caps below.
   - `LIBRARY_ANTHROPIC_BASE_URL` (optional) — send API-key calls to an
     Anthropic-compatible gateway instead of Anthropic, with the gateway's
     token as `LIBRARY_ANTHROPIC_API_KEY`. Unset: Anthropic's own API. Never
     set the SDK's `ANTHROPIC_BASE_URL` on the container for this
     ([llm-backends.md §9.8](llm-backends.md)).
   - `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD` — each household's AI spend cap
     per calendar month (in Amsterdam time), for a household whose own cap the operator has
     not set (`PATCH /api/admin/households/{id}/ai-cap`). Household 1 gets its
     own cap of $50 at the upgrade (migration 0060), unless it already has one. Every model call
     counts, on either LLM backend
     ([llm-backends.md §9](llm-backends.md)). Set it very high to turn the
     caps off.
   - `households.daily_ai_cap_usd` (optional, per household, no setting) — a
     cap on one household's AI spend per day, counted from midnight in
     Amsterdam, the same day as the instance's daily budgets
     (`llm_spend_day_start`, migration 0092). It is null, meaning no daily
     cap, for every household except the demo's, where `library demo setup`
     sets $2.00 (§1.5.7). It is checked after the monthly cap, under the same
     lock and with the same rule (spend so far plus the call's estimate must
     not exceed it). A call over it is refused with the same `429`
     `household_ai_budget_exhausted`, whose message says today's budget is
     used up and starts again at midnight, Amsterdam time. A background stage
     it stops records `reason: household_budget` with `"period": "day"`. No
     admin route sets it: `library demo setup` sets the demo's when it makes
     the household; after that, change it in the database
     ([admin.md §1.1.8](admin.md)).
   - Leave `LIBRARY_COOKIE_SECURE=true` and plan for HTTPS (1.5); set it
     to `false` only while testing over plain HTTP.

   Every setting is documented inline in
   [`.env.example`](../.env.example) — that file is the environment
   reference (it mirrors `src/library/config.py`).
4. **Start the stack:**

   ```console
   docker compose up -d --build
   docker compose ps        # wait until api/worker/db report healthy
   ```

   On a development machine — especially an Apple Silicon Mac — use `make up`
   instead, which starts `db migrate api worker` and stamps the commit into the
   image. See §1.2.1 for why the embedder is left out and what that costs.

   First build takes a few minutes (npm build + Python deps + OCR
   packages). Alternatively, skip building: CI publishes the same image
   to `ghcr.io/johnmathews/library` — add `image:
   ghcr.io/johnmathews/library:latest` to the `migrate`/`api`/`worker`
   services (or a small override file) and `docker compose pull`.
5. **Create the first user** (there is deliberately no signup endpoint), and
   make them an admin so they can reach the admin views and manage other
   users from the UI:

   ```console
   docker compose exec worker library user add anna --display-name "Anna" --admin --household 1
   # or promote an existing user: library user set-admin anna
   # prompts for a password; `library user --help` for passwd/disable/list
   ```

   The admin role gates global project mutations and the `/admin` views
   (system/architecture/coverage/users); see [admin.md](admin.md). The
   image bakes a CI-generated `coverage-summary.json` and `LIBRARY_GIT_SHA`
   so the System/Coverage views show real build and coverage data.
6. **Log in.** Browse to `http://<lxc-ip>:8000` (with
   `LIBRARY_COOKIE_SECURE=false` while there is no TLS yet) or to your
   proxied HTTPS hostname (1.5), sign in, upload a PDF on `/upload`, and
   watch it reach **Indexed**.
7. **Optional channels** — inbox folder (bind-mount your
   Syncthing-synced scan folder over `/data/inbox` on the `worker`
   service), email-in (`LIBRARY_EMAIL_*`), paperless-ngx import
   (`docs/migration.md`): all configured via `.env`; see
   [ingestion.md](ingestion.md). Filed and refused files are archived to
   **siblings of the inbox dir** by default
   (`LIBRARY_PROCESSED_DIR`/`LIBRARY_FAILED_DIR`, defaulting to
   `<parent-of-inbox-dir>/processed-documents` and `…/failed`). That default is
   fine when the inbox dir lives inside a persistent volume (here:
   `/data/processed-documents`, `/data/failed`), but if you bind-mount the inbox
   dir as its **own mount root** the parent is ephemeral container
   storage — set both vars explicitly to persistent paths.

### 1.2.1 The embedder is not a dependency of api/worker

`api` and `worker` deliberately carry **no `depends_on: embedder`**, and adding
one back will break local development on Apple Silicon.

Two reasons. First, it was **vacuous**: the condition was `service_started`,
which means the container process began — not that bge-m3 finished loading, which
takes a ~2 GB download on first run. It never provided the ordering guarantee it
appeared to. Second, embedding **must never block a document reaching
`indexed`**: `jobs.py` states that invariant and implements it, recording an
unreachable embedder as an ingestion event and continuing.

What the dependency did do was make `docker compose up` fail outright on arm64,
where text-embeddings-inference publishes no image — both `api` and `worker`
refused to start over a dependency neither needs. `--no-deps` was the standing
workaround; it is no longer necessary.

`platform: linux/amd64` was considered and **rejected**: TEI's CPU images target
AVX/AVX2, which Rosetta does not reliably provide, so the likely result is a
crash-loop under `restart: unless-stopped` — worse than an honest
"no matching manifest" pull error.

**What you lose without the embedder running:** semantic search and the semantic
half of Ask retrieval. Everything else — upload, the inbox folder, OCR,
extraction, the markdown layer, full-text search, and Ask over full-text hits —
works normally. Documents still reach `indexed`, each carrying an
`embedding_failed` event.

Production is unchanged: the full `docker compose up -d` still starts the
embedder, and CI's `compose-smoke` job boots this exact file and asserts that
`api`, `worker` and `db` report healthy, which is the regression guard.
(`embedder` and `migrate` declare no healthcheck, so they cannot be asserted on.)

### 1.2.2 `git_sha` on locally built images

All three built services (`migrate`, `api`, `worker`) take a `GIT_SHA` build arg
— compose builds a separate image per service, so one arg per service is
required. `make up` supplies `git rev-parse --short HEAD`.

Without it the arg is empty, `LIBRARY_GIT_SHA` is unset, and `/healthz` reports
`"git_sha": null` — indistinguishable from a deploy that failed to stamp. With
`make up`:

```console
$ curl -s localhost:8000/healthz
{"status":"ok","version":"0.1.0","git_sha":"2140ddf","ocr_models":"ok"}
```

## 1.3 How the frontend is served

The Docker image builds the Vue SPA in a `node:26-slim` stage and bakes
`frontend/dist` into the runtime image; the **api process serves it**
(no nginx, no separate frontend container):

- `/assets/*` (content-hashed bundles) — `Cache-Control: public,
  max-age=31536000, immutable`.
- Any other non-backend path — the real file if one exists (manifest,
  icons), else `index.html` with `Cache-Control: no-cache`, so deep
  links like `/documents/42` work and deploys take effect on reload.
- `/api`, `/mcp`, `/.well-known`, `/healthz`, `/metrics`, `/docs`,
  `/openapi.json`, `/redoc` are never shadowed; an unknown `/api/...`
  or `/.well-known/...` path returns a JSON 404.
- `/docs`, `/redoc` and `/openapi.json` are the operator's: signed out they
  answer a JSON 404 ([observability.md §8.2](observability.md)).

In **development** none of this applies: run `make dev` (API on :8000)
and `npm run dev` (Vite on :5173, proxying `/api` — see
[frontend.md](frontend.md)). The API only mounts the SPA when
`LIBRARY_FRONTEND_DIST` (default `frontend/dist`) contains an
`index.html`.

## 1.4 Healthchecks

| Service | Check |
|---------|-------|
| `db` | `pg_isready -U library` |
| `api` | Python stdlib `urllib` GET on `http://localhost:8000/healthz` (curl/wget are not in the slim image) |
| `worker` | Python one-liner: the `library` package imports and the database (which carries the job queue) accepts a connection — the worker has no HTTP surface, so DB reachability is the closest truthful "able to take jobs" signal |

`docker compose ps` shows all three as `healthy` when the stack is up.
CI's `compose-smoke` job boots this exact file and asserts healthy +
login on every push to `main`, and on branches when backend, frontend or
CI paths changed. It runs with MCP OAuth and metrics on, as production
does, and then makes one MCP call the way the tunnel and reverse proxy
forward it (`scripts/mcp_smoke.py`), with a public `Host` header. (It
also sends `X-Forwarded-Proto: https`, which uvicorn ignores in CI because
it trusts proxy headers only from `127.0.0.1`, so the scheme is not under
test there.) It checks that a request with no token gets
`401` naming the OAuth discovery document, then creates a token and runs
`initialize`, `notifications/initialized` and `tools/call library_stats`,
which must answer `isError: false`. The two steps after it check that the
call's `mcp_call` line is in `docker compose logs api` and that `/metrics`
counts it. In-process tests send `Host: testserver`, so this is the only
check that would catch a FastMCP Host/Origin regression like 3.4.3's.
Last, it makes two households with the CLI and runs the household isolation
probe against them (§1.5.6).

Note what the `api` healthcheck does *not* cover: `/healthz` returns 200
whenever the process is serving, so a `degraded` status still counts as
healthy to Docker. That is deliberate — a stale OAuth token or a missing
OCR model does not make the API unable to serve — but it means the
`status` field has to be read, not just the exit code. See §1.4.2.

### 1.4.1 Verifying the deployed version

`/healthz` is unauthenticated and returns the commit baked into the running
image, so a deploy can be confirmed with one request — no admin login:

```bash
curl -s https://library.<host>/healthz
# {"status":"ok","version":"0.1.0","git_sha":"<commit>","db_role":{"super":false,"bypassrls":false},"ocr_models":"ok"}
```

The `*_detail` fields of a degraded status (§1.4.2) name paths and errors on
the host, so `/healthz` gives them only to a caller on the machine itself,
such as the container healthcheck or `scripts/deploy.sh`, never through the
proxy ([observability.md §8.3](observability.md)).

`db_role` says whether the role the api connects as is a superuser or has
`BYPASSRLS` (§1.1.1). The api reads it once, at startup, and does not start
when either is true (§1.1.3), so a running api reports
`{"super":false,"bypassrls":false}`. Anything else, or `null` (the database
could not be reached at startup), means the check was turned off with
`LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK`, which a deployment must never set.

`git_sha` is the `GIT_SHA` build-arg CI bakes in (`ENV LIBRARY_GIT_SHA` →
`Settings.git_sha`); it is `null` on a locally-built/dev image. To confirm the
server is running the commit CI just promoted, compare it to `origin/main`:

```bash
test "$(curl -s https://library.<host>/healthz | jq -r .git_sha)" \
     = "$(git rev-parse origin/main)" && echo "up to date" || echo "STALE — redeploy"
```

A mismatch means the registry `:latest` moved but the box hasn't pulled +
recreated the container yet — retagging `:latest` never restarts a running
server. On the live host WUD does that within about a minute of `promote`
(§1.7.2 point 5); if WUD is paused, `scripts/deploy.sh --deploy` deploys by
hand under the deploy lock. The same
`git_sha` is also on the admin **System** view (`GET /api/admin/system`).

### 1.4.2 `status: "degraded"`

`/healthz` reports `ok` or `degraded`, and two fields can degrade it:

| Field | `degraded` when | Fix |
|-------|-----------------|-----|
| `claude_credentials` | the Claude OAuth token is expired or unrefreshable, and some surface uses the subscription backend | re-authenticate — see [llm-backends.md](llm-backends.md) |
| `ocr_models` | a vendored RapidOCR weight is missing from the image (`models/ocr/` did not ship) | rebuild/redeploy the image; if the files are absent from the checkout too, `python -m scripts.fetch_ocr_models` |

`ocr_models` exists because the photo OCR engine is built lazily, on the
first document that needs it. Without this field a deploy whose image
lost the weights comes up entirely green and then fails one JPEG, PNG,
HEIC or gate-retried scan at a time, hours later (GH #109). The check is
existence-only; `docker compose exec api python -m
scripts.fetch_ocr_models --check` additionally verifies checksums, and
`compose-smoke` runs exactly that against both the `api` and `worker`
containers.

## 1.5 Reverse proxy (HTTPS)

Session cookies default to `Secure`, so put TLS in front for real use.
Library is one plain HTTP upstream — no websockets; `/mcp` (streamable
HTTP) just needs to be passed through like everything else. With MCP
OAuth on, the proxy must also pass the discovery paths
`/.well-known/oauth-protected-resource*` and
`/.well-known/oauth-authorization-server*` (and optionally
`/.well-known/openid-configuration*`) to Library; an auth proxy in front
must bypass exactly the paths in [mcp.md §1.6](mcp.md).

`LIBRARY_PUBLIC_BASE_URL` set to the public `https://` origin turns MCP
OAuth on; `LIBRARY_OAUTH_REDIRECT_ALLOWLIST` controls which client
redirect URIs are allowed (see `.env.example`).

Caddy (automatic certificates):

```caddyfile
library.example.org {
    reverse_proxy lxc-library:8000
}
```

nginx (or what Nginx Proxy Manager generates):

```nginx
server {
    listen 443 ssl;
    server_name library.example.org;
    # ... ssl_certificate / ssl_certificate_key ...

    location / {
        proxy_pass http://lxc-library:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Uploads up to LIBRARY_MAX_UPLOAD_BYTES (default 100 MB):
        client_max_body_size 100m;
    }
}
```

In Nginx Proxy Manager: a single proxy host to `lxc-library:8000`, no
websocket support needed; raise the upload size as above in the custom
config. Keep `LIBRARY_COOKIE_SECURE=true` once HTTPS terminates at the
proxy — the cookie flag is about what the *browser* sees.

### 1.5.1 Client IP for rate limiting

Login failures, the OAuth endpoints (`/mcp/token`, `/mcp/register`,
`/mcp/authorize`, `/mcp/revoke`) and the demo login (§1.5.7) are
rate-limited per client (limits: `docs/api.md` §1.9.1 and §1.9.10,
`docs/mcp.md` §1.4). Uvicorn runs without
`--proxy-headers`, so behind any reverse proxy the socket peer is the proxy
and every user would share one bucket. Two settings fix that together:

```
LIBRARY_TRUSTED_CLIENT_IP_HEADER=CF-Connecting-IP
LIBRARY_TRUSTED_PROXY_CIDRS=172.18.0.0/16
```

- `LIBRARY_TRUSTED_CLIENT_IP_HEADER` names the header the proxy sets to the
  real client address. Behind cloudflared that is `CF-Connecting-IP`
  (Cloudflare sets it; Traefik forwards it untouched).
- `LIBRARY_TRUSTED_PROXY_CIDRS` is a comma-separated list of networks
  (`10.0.0.0/8`, `172.18.0.5/32`, `fd00::/8`) that the proxy connects from.
  The header counts **only** when the socket peer is inside one of them. Any
  other caller, such as a browser on the LAN reaching the published port
  directly, is keyed on its own address whatever header it sends, so it
  cannot pick a fresh key per request and dodge the limit. Use the address
  of the container or host that opens the connection to Library: for a proxy
  on the same Docker network, the network's subnet from
  `docker network inspect <network>` (the `IPAM.Config[].Subnet` field), or
  the proxy container's own address with `/32`.

Leave both unset when the app is reached directly or the proxy sets no such
header. A value that is not a network (for example a bare hostname) stops
the app at startup with a validation error naming the setting.

**The header alone is ignored.** With `LIBRARY_TRUSTED_CLIENT_IP_HEADER`
set and `LIBRARY_TRUSTED_PROXY_CIDRS` empty, no peer is trusted, so every
client is keyed on its socket peer and the API logs a warning at startup
saying the header is ignored. Behind a proxy that means everyone shares the
proxy's bucket until the networks are set. The settings are host
configuration (the ansible-templated `.env` for the live instance). When MCP
OAuth is on and the header is unset, the API also logs a warning at
startup: set both before exposing `/mcp*` to the internet, or one caller
can use up the shared token budget and stall every connector's token
refresh.

### 1.5.2 Account security settings

| Setting | Default | What it does |
|---------|---------|--------------|
| `LIBRARY_SESSION_TTL_DAYS` | `30` | A session ends after this many days without use |
| `LIBRARY_SESSION_ABSOLUTE_DAYS` | `90` | A session ends this many days after sign-in, however active |
| `LIBRARY_PASSWORD_BREACH_CHECK` | `true` | Check new passwords against Have I Been Pwned (`docs/api.md` §1.9) |
| `LIBRARY_INGEST_PER_USER_PER_HOUR` | `300` | Uploads and notes, web and MCP together, one account may make in an hour |
| `LIBRARY_INGEST_PER_HOUSEHOLD_PER_HOUR` | `600` | The same, for all of a household's members together |
| `LIBRARY_AI_REQUESTS_PER_USER_PER_HOUR` | `60` | Ask questions and chart drafts one account may send in an hour |
| `LIBRARY_AI_REQUESTS_PER_HOUSEHOLD_PER_HOUR` | `150` | The same, for all of a household's members together |
| `LIBRARY_HOUSEHOLDS_CREATED_PER_USER_PER_DAY` | `5` | Households one account may create in a day |
| `LIBRARY_INVITE_REDEMPTIONS_PER_USER_PER_HOUR` | `30` | Invite links one account may preview or accept in an hour |

The last six are per-account limits (`docs/api.md` §1.2.1). They key on the
signed-in account and its household, not on the client address, so they
need nothing from §1.5.1. Over one, the route answers `429` with
`Retry-After`. `0` turns that limit off. The defaults were chosen by the
operator on 2026-12-04, and the upload count is set high so that a large
batch dropped at once still goes through. Separately, an MCP request body is
capped at `ceil(LIBRARY_MAX_UPLOAD_BYTES * 4/3)` plus 1 MiB (`docs/mcp.md`
§1.4).

The breach check needs outbound HTTPS to `api.pwnedpasswords.com`. It sends
only the first five characters of the password's SHA-1 hash and waits at
most 2 seconds. If the service cannot be reached, the API logs a
`password breach check skipped` warning and accepts the password, so a
host without internet access still works; set the check to `false` there
to skip the wait. Tests and the e2e stack run with it off.

### 1.5.3 Account mail

Library mails verification links, password reset links and invites
([accounts.md](accounts.md)). Until a provider is set up, leave mail
`disabled`: invites still work by passing the link on, and nobody can reset a
forgotten password except the operator (`library user passwd`).

| Setting | Default | What it does |
|---------|---------|--------------|
| `LIBRARY_MAIL_TRANSPORT` | `disabled` | `smtp`, `memory` (tests and e2e only) or `disabled` |
| `LIBRARY_MAIL_FROM` | — | The sender, such as `Library <library@example.com>`. Required by `smtp` |
| `LIBRARY_MAIL_SMTP_HOST` | — | The provider's SMTP server. Required by `smtp` |
| `LIBRARY_MAIL_SMTP_PORT` | `587` | `465` for `tls` |
| `LIBRARY_MAIL_SMTP_SECURITY` | `starttls` | `starttls`, `tls`, or `none` for a relay on the same host |
| `LIBRARY_MAIL_SMTP_USERNAME`, `LIBRARY_MAIL_SMTP_PASSWORD` | — | The provider's credentials; leave both unset for no login |
| `LIBRARY_MAIL_SMTP_TIMEOUT_SECONDS` | `20` | How long one connection may take |

`smtp` also needs `LIBRARY_PUBLIC_BASE_URL`, the base of every link; without
any of the three the api and worker refuse to start and name what is
missing. The sender's domain needs the provider's SPF and DKIM records. The
worker sends account mail (a job, retried on a transient failure); the api
sends invite mail.

### 1.5.4 Public signup

Off by default ([accounts.md §1.7](accounts.md)). Turned on, anyone who can
reach the site can create an account and a household of their own. The api
refuses to start with it on until mail works (§1.5.3), the client's address
is known behind the proxy (§1.5.1: both `LIBRARY_TRUSTED_CLIENT_IP_HEADER`
and `LIBRARY_TRUSTED_PROXY_CIDRS`), cookies are `Secure`
(`LIBRARY_COOKIE_SECURE`, the default) and the secret below is set. It names
each missing one.

**The terms and privacy notice are optional** (the owner's decision of
2026-12-05, [ADR 0001 §6](adr/0001-open-signup-multi-household.md)). Leave
all three legal settings unset and signup asks for no acceptance; set all
three, with both files readable, and every signup accepts the current
version. Setting only some of them refuses at startup, naming what is
missing ([accounts.md §1.8](accounts.md)).

| Setting | Default | What it does |
|---------|---------|--------------|
| `LIBRARY_SIGNUP_ENABLED` | `false` | Off: every signup route answers `404` |
| `LIBRARY_SIGNUP_TERMS_VERSION` | — | Optional, with the two below (all three or none). The version of the terms and privacy notice a signup accepts, such as `2026-12`. Raise it when either text changes |
| `LIBRARY_TERMS_PATH`, `LIBRARY_PRIVACY_PATH` | — | Optional, with the version above. The two Markdown files, served at `/api/legal/terms` and `/api/legal/privacy` whether or not signup is on. Read on each request, at most 256 KiB |
| `LIBRARY_SIGNUP_DAILY_PER_CLIENT` | `5` | Signups a day from one client address |
| `LIBRARY_SIGNUP_DAILY_PER_DOMAIN` | `20` | Signups a day to one email domain |
| `LIBRARY_SIGNUP_DAILY_GLOBAL` | `200` | Signups a day in all |
| `LIBRARY_ALTCHA_HMAC_SECRET` | — | Signs the proof-of-work challenges; at least 32 characters (`openssl rand -hex 32`). Changing it voids the challenges handed out |
| `LIBRARY_ALTCHA_MAX_NUMBER` | `250000` | How hard a challenge is: the highest number the browser may have to try. Higher costs a bot more, and a person's phone too |
| `LIBRARY_ALTCHA_CHALLENGE_TTL_SECONDS` | `600` | How long a challenge stays valid |
| `LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES` | `false` | **Local test stacks only.** Lets signup start with `LIBRARY_COOKIE_SECURE=false`, and only while `LIBRARY_PUBLIC_BASE_URL`'s host is `localhost` or a loopback address. Anywhere else startup still refuses. Never set it on a server |

The per-client limits need the real client address, which is why §1.5.1
must be set up first: behind a proxy that is not trusted every signup would
count as the proxy's, and a few strangers would close signup for a day. When
terms are set up, the legal files must be readable by the api container, so
mount them into it.
The worker purges unverified signups every night; nothing to schedule.

### 1.5.5 Security headers, the API docs and `/metrics`

Every answer carries a Content-Security-Policy, `nosniff`, `Referrer-Policy`,
`Permissions-Policy`, a frame refusal and, while cookies are `Secure`, HSTS.
[observability.md §8](observability.md) lists them with the policy itself.

| Setting | Default | What it does |
|---------|---------|--------------|
| `LIBRARY_CSP_ENFORCE` | `false` | Off: the policy is sent Report-Only, and the browser only reports what it would block. On: the browser blocks it |
| `LIBRARY_METRICS_TOKEN` | — | Set: `/metrics` answers only `Authorization: Bearer <token>`, and `401` otherwise. Give Prometheus the same token |

Before the site faces the internet:

1. Deploy with `LIBRARY_CSP_ENFORCE` off, open every page, the signup page
   included, and read the browser console for policy reports.
2. With none left, set `LIBRARY_CSP_ENFORCE=true` and restart the api.
3. Set `LIBRARY_METRICS_TOKEN` (`openssl rand -hex 32`) and the scrape's
   bearer token together.

The API docs (`/docs`, `/redoc`, `/openapi.json`) need the operator's sign-in,
so they need no proxy rule of their own.

### 1.5.6 Probing household isolation

`scripts/isolation_probe.py` checks from outside that two households cannot
reach each other. It needs two accounts, each working in a household of its
own, and talks to the site over HTTP as a browser and an MCP client do. It
needs Python 3 and nothing else. An account made by signup signs in with its
email, so give the email as `--user-a` or `--user-b`.

Give it the HTTPS origin, never the plain-HTTP LAN one. The session cookies are
`Secure` (`LIBRARY_COOKIE_SECURE`, on by default), and the probe keeps them in
Python's standard `CookieJar`, which sends a `Secure` cookie only over HTTPS.
Over plain HTTP the login succeeds and every request after it answers `401`.
CI's compose-smoke runs it over plain HTTP only because that job sets
`LIBRARY_COOKIE_SECURE=false`; production keeps the default.

```sh
export ISOLATION_PROBE_PASSWORD_A='...' ISOLATION_PROBE_PASSWORD_B='...'
python3 scripts/isolation_probe.py --base-url https://library.example.com \
  --user-a probe-a@example.com --user-b probe-b@example.com
```

Each account files a marker note, whose title and text carry a random word.
Then, both ways round:

| Check | Passes when |
|-------|-------------|
| `by-id` | the other's note, at `/api/documents/{id}`, `/original` and `/markdown`, answers exactly as an id no document has: `404`, same body |
| `search` | a search for the other's marker finds nothing |
| `events` | the account's event stream (`/api/events`) shows no event of the other's note |
| `mcp` | through an API token, `get_document` of the other's note fails exactly as for an absent id, and `search_documents` for its marker finds nothing |

Each check first makes sure the account reaches its own note the same way,
and search must find that very note. If it cannot, the check fails: it has
proved nothing, and a site that shows nobody anything would otherwise pass.
The events check waits up to `--sse-timeout` seconds (default 60) for each
stream to show its own note, so the worker must be running.

- `--document-a ID`, `--document-b ID` (repeatable): a document already in
  that household, such as an uploaded marker document. The by-id and MCP read
  checks cover it too, both ways.
- `--marker-a TEXT`, `--marker-b TEXT` (repeatable): text already filed in
  that household, such as the subject of a mail sent to its plus-address
  (§1.7.7). The search check then also requires that household to find it and
  the other not to.
- `--host` is for CI only: the `Host` header for `/mcp/` in compose-smoke,
  where the base URL is `localhost`. Against the live site leave it out.

Exit status 0 means every check passed. 1 means a check failed, each problem
on its own `isolation-probe: FAIL` line. 2 means the probe could not run, or
could not clean up: a login failed, the site was unreachable or answered
something that is not JSON (an access proxy's sign-in page, say), both
accounts work in the same household, or a token could not be revoked or an
account logged out. Each of those is named on an `isolation-probe: ERROR`
line, a token by its id. Revoke one left behind in that account's settings.

What the probe leaves on the server: its two notes, one in each household.
It revokes the two API tokens it made, which leaves its two MCP sessions
unusable, and it logs both accounts out. Use throwaway accounts and erase their
households afterwards (§1.7.5). Compose-smoke runs the probe against two
households made with `library user add --new-household` (§1.4).
`tests/test_isolation_probe.py` runs it against a test server with one
household filter removed at a time, including on `/original` alone, and
checks that it fails and names the check.

### 1.5.7 The public demo

Off by default. On, the sign-in page offers "Try the demo": one click makes a
throwaway viewer account in the demo household and signs the visitor in
([api.md §1.9.10](api.md)). The demo also needs that household, which
`library demo setup` makes in the worker ([admin.md](admin.md)); until it
exists both demo routes answer `404`, as they do with the flag off.

| Setting | Default | What it does |
|---------|---------|--------------|
| `LIBRARY_DEMO_ENABLED` | `false` | Off: `GET` and `POST /api/auth/demo` answer `404` and the sign-in page shows no demo button. The kill switch: turning it off stops new demo sessions at once |
| `LIBRARY_DEMO_LOGINS_PER_CLIENT_PER_HOUR` | `10` | Demo sessions one client address may start in an hour; past it `429` with `Retry-After` |
| `LIBRARY_DEMO_MAX_ACCOUNTS` | `300` | Live demo accounts at most. At the ceiling a visitor gets `503` "The demo is full. Try again tomorrow." until the daily reset deletes the accounts |

The per-client limit needs the real client address, so set up §1.5.1 first:
behind an untrusted proxy every visitor counts as the proxy, and ten visits an
hour from anyone would close the demo for everyone. The limit is counted in
the api process, like the login limits, so a restart forgets it.

To switch it on:

1. Make the demo household once, in the worker:

   ```console
   docker compose exec worker library demo setup
   ```

   It makes the household "Demo library", its owner "Demo owner" (an
   account that cannot sign in), its AI caps ($2.00 a day, $62.00 a month)
   and the made-up archive, then queues the thumbnails and embeddings.
2. Set `LIBRARY_DEMO_ENABLED=true` and recreate the api and the worker
   (`docker compose up -d api worker`). The worker's `demo_reset` task then
   resets the demo every day at 08:07 UTC.
3. In a private window, press "Try the demo" on the sign-in page.

A `POST /api/auth/demo` that the browser marks `Sec-Fetch-Site: cross-site`
gets `403`, so a form on another site cannot swap a signed-in member's
session for a demo one ([api.md §1.9.10](api.md)). To switch it off, set the flag back to `false` and
recreate both; to take it away entirely, run
`library demo remove --confirm "Demo library"` after that, which deletes the
demo accounts and the owner and queues the household's erasure
([admin.md §1.1.8](admin.md)).

## 1.6 Backups

This section is the general guidance for a repo-based deploy. The **live
instance uses a different, already-automated topology** (file store
on TrueNAS NFS with ZFS snapshots + replication; local `pgdata` captured by the
daily PBS LXC backup) — see §1.7.2 point 3.

Two named volumes hold everything; back up both.

**Database — logical dump (restores anywhere):**

```console
docker compose exec -T db pg_dump -U library -Fc library \
  > /var/backups/library/library-$(date +%F).dump
```

Cron it daily (e.g. `/etc/cron.daily/library-pgdump`) and prune old
dumps. The dump includes the Procrastinate job tables; pending jobs are
re-runnable, so losing in-flight jobs to a restore is harmless.

**Originals — the `/data` volume.** Files are content-addressed and
immutable, which makes any file-level copy safe:

```console
docker run --rm -v library_library_data:/data -v /var/backups/library:/backup \
  alpine tar czf /backup/library-data-$(date +%F).tar.gz -C /data .
```

**Proxmox Backup Server alternative:** vzdump/PBS snapshots of the whole
LXC capture both Docker volumes (under
`/var/lib/docker/volumes/library_{pgdata,library_data}`) consistently
enough for a homelab — Postgres recovers a crash-consistent snapshot via
WAL replay. The belt-and-braces setup is PBS for the machine plus the
nightly `pg_dump` for a database you can restore selectively.

**Restore** (fresh machine): deploy per 1.2 up to step 4, stop api +
worker, then:

```console
docker compose stop api worker
docker compose exec -T db pg_restore -U library -d library --clean --if-exists \
  < library-YYYY-MM-DD.dump
docker run --rm -v library_library_data:/data -v /var/backups/library:/backup \
  alpine tar xzf /backup/library-data-YYYY-MM-DD.tar.gz -C /data
docker compose up -d
```

The dump carries the grants to `library_app` and `library_system`
(§1.1.1), and `pg_restore` reports an error for each grant whose role is
missing. Bringing the stack up first, as above, runs `db-roles`, which
creates both roles before the restore. It also carries the owner of the
`SECURITY DEFINER` functions: `documents_matching`, which full-text search
runs through, and the others the app role calls to read across households
([architecture.md §1.5.3](architecture.md)). Restored without
`library_system`, they would stay owned by whoever ran the restore; check
`\df+ documents_matching` and `\df+ document_storage_by_household` name
`library_system` as owner.

The dump does not carry settings made with `ALTER ROLE ... IN DATABASE`,
which live in the cluster, not the database. Two migrations set one for
`library_app`: 0090 turns JIT off, and 0094 ends a transaction left idle for
30 minutes (#287). After restoring into a new cluster run, as the owner,
`ALTER ROLE library_app IN DATABASE library SET jit = off` and
`ALTER ROLE library_app IN DATABASE library SET idle_in_transaction_session_timeout = '30min'`,
and check that `SELECT * FROM pg_db_role_setting` lists both.

Derived artifacts (thumbnails, searchable PDFs) are re-derivable; only the
originals (`households/<h>/originals/`, and the legacy `originals/` until it
is adopted, §1.7.4) and the database are irreplaceable.

## 1.7 Upgrades

```console
cd /opt/library
git pull
docker compose up -d --build      # or: docker compose pull && docker compose up -d  (ghcr image)
```

`compose up` recreates only changed containers. The `migrate` service
runs `alembic upgrade head` before api/worker start (they depend on its
successful completion), so schema migrations are automatic. A migration
waits at most 5 seconds for a lock (`lock_timeout`, `migrations/env.py`):
one that cannot get it fails and rolls back, and on the live host WUD's
script then stops before it recreates api and worker
([runbooks/deploy.md §1.3](runbooks/deploy.md)). The `db`
image is pinned to a Postgres minor; major-version upgrades are a
deliberate dump/restore, not a pull.

Roll back by checking out the previous tag/commit and `docker compose up
-d --build` again — but note migrations are not automatically reversed;
restore the pre-upgrade `pg_dump` if a downgrade must cross a migration.

### 1.7.1 Upgrading to semantic Ask (pgvector + embedder)

The Ask release swaps the `db` image to `pgvector/pgvector:pg17` and adds the
`embedder` service. Steps (with the gotchas seen on the live LXC —
see 1.7.2 for that instance's exact shape):

1. **Back up the DB first** — always, before any DB image change:
   `docker exec <db> pg_dump -U library -Fc library > library-pre-ask.dump`.
2. **Bump RAM** to 8 GB or more (the embedder needs ~3 GB resident, under a
   6 GB `mem_limit`).
3. **Edit the compose**: swap the `db` image; add the `embedder` service; add
   `LIBRARY_EMBEDDING_SERVICE_URL` to api/worker. Do **not** add a
   `depends_on: embedder` — see §1.2.1.
4. `docker compose pull && docker compose up -d` — the `migrate` job enables
   the `vector` extension and creates `document_chunks`, `ask_threads`, and
   `ask_turns`; the
   `embedder` downloads bge-m3 (~2 GB) into its cache volume on first start.
5. **Collation check (important).** If the *old* `db` image's glibc differs
   from `pgvector/pgvector:pg17`'s (e.g. a newer `postgres:17` → the pgvector
   image, which trails on an older Debian/glibc), the cluster logs
   `WARNING: database "library" has a collation version mismatch`. Text indexes
   were built under the old sort order — rebuild them:

   ```console
   docker exec <db> psql -U library -d library -c "REINDEX DATABASE library;"
   docker exec <db> psql -U library -d library -c "ALTER DATABASE library REFRESH COLLATION VERSION;"
   ```

   (A *fresh* cluster avoids this entirely — the compose sets
   `POSTGRES_INITDB_ARGS=--locale=C.UTF-8`, a libc-independent collation. This
   only bites when reusing an existing pgdata across a glibc change.)
6. **Embedder OOM guard.** TEI's default `--max-batch-tokens 16384` warmup
   allocation can OOM-kill bge-m3 even at a 4 GB limit. The compose runs it with
   `--max-batch-tokens 2048` and `mem_limit: 6g` — keep those (we embed
   page-sized chunks, so 2048 is plenty). Symptom if it's too low:
   `docker inspect <embedder> --format '{{.State.OOMKilled}}'` is `true` and the
   container restart-loops right after "Warming up model".
7. **Backfill embeddings** for documents indexed before this release:

   ```console
   docker compose exec worker library backfill-embeddings
   ```

   Idempotent and throttleable (`--limit N`); the worker embeds on CPU
   (~6 min per ~100 docs). See [ask.md](ask.md) §1.5.
8. **Backfill summaries** for documents indexed before extraction produced a
   summary:

   ```console
   docker compose exec worker library backfill-summaries
   ```

   Re-runs extraction (honours user edits + the daily budget) for indexed docs
   with no summary; throttleable (`--limit N`). Needs `LIBRARY_ANTHROPIC_API_KEY`
   and the worker running. See [ingestion.md](ingestion.md) §"Backfill summaries".
9. **Ask answering needs an Anthropic key.** `POST /api/ask` returns `503`
   without `LIBRARY_ANTHROPIC_API_KEY` (only the answer step calls Claude;
   embedding/indexing is local). Retrieval works without it.

### 1.7.2 The live Library LXC instance

The production instance does **not** use this repo's `docker-compose.yml`
(that file is a dev / CI-smoke reference). The live compose at
`/srv/apps/docker-compose.yml` on the live LXC is **templated from the
`home-server/proxmox-setup` Ansible repo — that repo is the deploy source of
truth for the container wiring, mounts, and memory limits.** This repo owns the
image; proxmox-setup owns how it is run. Concrete details:

1. **Access:** `ssh library` (root; `libraryt` over Tailscale). The older SSH
   names `documents` and `documentst` are no longer used, though the container's own
   hostname is still `documents`. The LXC was named `paperless` until 2026-10-11,
   when the home-server repo renamed it. Compose at `/srv/apps/docker-compose.yml`
   (back it up before editing — `cp` to a `.bak-<ts>`); env in `/srv/apps/.env`.
   Edit the compose in the proxmox-setup repo and re-apply, rather than editing
   the host copy by hand, so the source of truth stays authoritative.
2. **Services:** `library-db` (pgvector, bind mount `/srv/apps/library/pgdata`),
   `library-embedder` (`mem_limit: 6g`, cache bind mount
   `/srv/apps/library/embedder-cache`), `library-migrate` (one-shot),
   `library-webserver` (`:8010`→8000), `library-worker`. Images are
   `ghcr.io/johnmathews/library:latest`.
3. **Storage & backups (see §1.6).** Library's file store (`/data`) and inbox
   folder are bind-mounted from the **TrueNAS `document-store` NFS dataset**
   (`/mnt/nfs/document-store` → `data/`→`/data`, `inbox/`→`/inbox`), so the
   corpus is not on the 16 GB LXC rootfs. Because `/inbox` is its **own mount
   root**, the automatic sibling default for the inbox archive dirs would
   resolve to the ephemeral container root (`/processed-documents`, `/failed`) — the
   `library-worker` service **must** set `LIBRARY_PROCESSED_DIR=/data/processed-documents`
   and `LIBRARY_FAILED_DIR=/data/failed` explicitly in the proxmox-setup compose
   **before** pulling an image with the sibling-archive change (the startup
   auto-migration moves the archive to wherever these resolve). The database
   (`pgdata`) stays **local** at `/srv/apps/library/pgdata` on the LXC disk. Backup coverage follows from
   this split: the **daily PBS backup of the LXC** captures `pgdata` (local),
   while the file store is covered by **TrueNAS ZFS snapshots + replication** of
   `tank`. No separate `pg_dump` cron is required for disaster recovery.
4. **Both `/srv/apps/.env` and the compose file are rendered by ansible**, from
   the `document_library_lxc` role's templates in the home-server repo. Nothing else regenerates
   them (Portainer does not). A hand edit on the host, in either file, is
   reverted the next time the role runs, so make every durable change in the
   role's template, re-apply it, and diff the rendered file against the live
   one. The Anthropic key for Ask has been set on `library-webserver`'s
   `environment:` block rather than in `.env`; that block is templated too.
5. **Deploys are automatic.** What's Up Docker (`wud`, configured by the
   proxmox-setup role) polls ghcr every minute and deploys each new `:latest`
   with `/srv/apps/wud-deploy-library.sh`: pull, migrate, start web + worker,
   wait for health. **`scripts/deploy.sh`** (`make deploy`) therefore verifies
   by default rather than deploying: it waits for `/healthz` to report HEAD,
   checks the DB revision against the image's Alembic head, removes compose
   leftovers and prunes the old images. `scripts/deploy.sh --deploy` is the
   manual deploy for when WUD is paused: under a host lock WUD's script also
   takes, it pulls, runs the migration once (`docker compose run --rm --no-deps -T
   library-migrate`) and then `up -d --no-deps library-webserver
   library-worker` (never `stop` the db). Two deployers at once ran the
   migration twice on 2026-11-06. See the focused
   [deploy runbook](runbooks/deploy.md). The root disk is only 16G, and each
   deploy's leftover image is 1.4GB.
6. **Database roles.** The live services must connect as `library_app`
   and `library_system` before an image with row-level security deploys:
   that image refuses to start as the owner, `library` (§1.1.3). Migration
   `0045` creates both roles without a login and grants them. The switch,
   in the `document_library_lxc` role:
   1. give both roles a login and a password, once, as the owner:
      `ALTER ROLE library_app LOGIN PASSWORD '…'` and
      `ALTER ROLE library_system LOGIN PASSWORD '…'` (the same statements
      as `docker/db-roles.sql`, which an ansible task can run on every
      apply);
   2. set `LIBRARY_DATABASE_URL` to `library_app` for
      `library-webserver` and `library-worker`, and
      `LIBRARY_SYSTEM_DATABASE_URL` to `library_system` for
      `library-worker` only: since migration 0083 the webserver ignores it
      and warns when it is set ([ADR 0002](adr/0002-api-holds-no-system-role.md));
   3. set `LIBRARY_MIGRATE_DATABASE_URL` to the owner URL for
      `library-migrate`, which the WUD deploy script and
      `scripts/deploy.sh --deploy` both run;
   4. after the deploy, `/healthz` reports
      `"db_role":{"super":false,"bypassrls":false}`. Do not deploy the
      row-level security image until it does.

   Pointing `LIBRARY_DATABASE_URL` back at `library` undoes it only on an
   image without row-level security. On one with it, roll the image back
   first: stop WUD, run the migration's downgrade as the owner, and deploy
   the previous image.
7. **After the per-household storage image deploys** (the one with
   migration `0050`), move the file store into household 1's root, on the
   host, as §1.7.4 describes:

   ```console
   ssh library
   docker exec library-worker library storage adopt-legacy --check   # counts the legacy files, exits 1
   docker exec library-worker library storage adopt-legacy           # moves them
   docker exec library-worker library storage adopt-legacy --check   # exits 0: none left
   ```

   `/data` is the `data/` directory of the TrueNAS NFS dataset, and
   `/data/households/` is created inside it, so the move is a rename within
   one NFS mount: no file is copied. If `households/` were ever mounted from
   somewhere else, the command refuses before moving anything (§1.7.4).
   Until it has run, the app reads household 1's files from the old paths,
   so nothing is missing in the meantime.

### 1.7.3 Dependency security updates

Dependabot raises security PRs for the Python (`uv.lock`) and frontend
(`frontend/package-lock.json`) dependencies. It groups them, so each
ecosystem gets one PR carrying every available fix (`.github/dependabot.yml`,
`applies-to: security-updates`). Version updates are off for both
(`open-pull-requests-limit: 0`). Docker digests and GitHub Actions still get
weekly version PRs. The `python` base image gets digest refreshes of its 3.13
tag only: an `ignore` rule drops minor and major bumps, because the venv the
builder stage compiles is for 3.13. Moving Python changes both stages and
`.python-version` together.

1. Merge a grouped PR like any other: green CI, squash, then verify the
   deploy with `scripts/deploy.sh`.
2. If it's red, or stale and conflicted, don't fix it in place. Re-create
   the upgrade on a branch (`uv lock --upgrade-package …` or `npm update …`)
   and close the bot PR with a pointer. GitHub runs no PR checks on a
   conflicted PR, so it can sit "mergeable" with no e2e at all.
3. A fix that needs a new major goes in its own PR, after its changelog
   is read.
4. An alert that has no compatible fix, or doesn't reach Library, is
   dismissed with a reason, not left open. One current exception: mcp is
   held on 1.28.1 ([MCP §1.2](mcp.md)).
5. `frontend/package.json` has two `overrides`. They force minimatch 11
   under editorconfig and glob 14 under js-beautify, which
   `@vue/test-utils` pulls in and which loads both only from its CLI.
   Remove them once js-beautify accepts those versions itself, and check
   with `npm ls minimatch glob`.

### 1.7.4 Moving the file store into household 1's root

Files are stored per household, under `/data/households/<h>/`
([architecture.md §1.3.2](architecture.md)). A store from before that keeps
its files at `/data/originals/` and `/data/derived/`, and they are all
household 1's. Since migration 0082's release (§1.7.9) nothing reads them
there: the api and the worker refuse to start while a file is left in the
legacy layout, with a CRITICAL line naming one and this command. Move them
once, before upgrading to that release (the release before it reads both
layouts, so the move needs no downtime). With the api already refusing, run
the command in a one-off container, `docker compose run --rm --no-deps api
library storage adopt-legacy`, instead of `exec`:

```console
docker compose exec worker library storage adopt-legacy --check   # how many legacy files remain; exit 1 while any do
docker compose exec worker library storage adopt-legacy           # move them into /data/households/1/
docker compose exec worker library storage adopt-legacy --check   # exit 0
```

- **It renames, it never copies.** Each file moves to the same relative path
  under `/data/households/1/` (`originals/ab/cd/<sha>` becomes
  `households/1/originals/ab/cd/<sha>`). That needs the source and the
  destination on one filesystem: the command compares the two directories'
  devices first and refuses, changing nothing, when they differ. Mount
  `/data` as one volume, with `households/` inside it.
- **It is safe to stop and run again.** Each file is moved on its own, by a
  hard link at the new path and then removing the old name, so an
  interruption leaves every file at one path or both, never neither. A
  second run finishes the work; a run with nothing left to move does
  nothing.
- **It never replaces a file.** When the destination already has a file,
  the two are compared by SHA-256. The same bytes: the legacy copy is
  removed. Different bytes: the command reports a conflict, leaves both
  files, carries on with the rest and exits 1, and `--check` keeps failing.
  A conflict means the app wrote that path after the upgrade (a note edited,
  a thumbnail regenerated), so the file at the new path is the current one.
  Look at both, delete the legacy file, and run the command again.
- **It needs no database.** It moves files and reads only `LIBRARY_DATA_DIR`,
  so it runs with the database down too. Every legacy file is household 1's,
  because no other household could hold a document before the per-household
  roots existed.

**Rolling back.** The image before the per-household roots reads only the
legacy paths. Before deploying it, move household 1's files back with the
same command run backwards:

```console
docker compose exec worker library storage adopt-legacy --reverse           # households/1/ back to originals/ and derived/
docker compose exec worker library storage adopt-legacy --reverse --check   # exit 0 once households/1/ is empty
```

`--reverse` follows the same rules (same device, one file at a time, no file
replaced) and moves every file of household 1's root, including those
written since the upgrade. Files of any other household are not moved and
are reported: the legacy layout has no place for them, and the older image
could not serve them anyway. Migration `0050`'s downgrade recreates the
instance-wide uniques, which fails once two households hold the same file,
paperless id or open Message-ID; past that point, roll back by restoring a
backup.

### 1.7.5 Household exports, erasure and reset on the host

- **Exports** are zip files under `/data/households/<h>/exports/`, inside the
  `/data` volume, so the volume backup (§1.6) carries them while they live.
  The worker writes them, the api serves them. A daily job removes each one
  seven days after it finished, and any whose database row is gone.
- **Erasure** removes `/data/households/<h>/` and nothing else
  ([admin.md §1.1.5](admin.md)). Backups and snapshots taken before it still
  hold the household's files and rows until they expire: an erasure
  requested for privacy reasons is complete only once the oldest backup
  holding it is gone, so keep backup retention as short as recovery allows.
  Each erasure logs one line, `household erased: household_id=<h> ...`, with
  counts and no names, in the worker's log.
- **Household 1** cannot be erased while files remain in the legacy layout
  (§1.7.4): run `library storage adopt-legacy` first. Reset removes each
  reset document's files from the household's root only.
- **Reset** of a demonstration household runs on the host, through the
  system role like the other operator commands:

  ```console
  docker compose exec worker library household reset --household 7 --confirm "Example household"
  ```

  It refuses while one of the household's jobs is running; run it again
  when the worker is idle. For the public demo's household use
  `library demo reset` instead (§1.5.7): it deletes the visitors' accounts
  first, waits for the household's jobs and seeds the archive again.

### 1.7.6 The secret key

`LIBRARY_SECRET_KEY` encrypts the secrets Library keeps for a household:
its PDF passwords, and its mail-in address token (§1.7.7). Make one once and keep it with the other secrets
(the vault behind the `.env`):

```console
docker compose exec worker library secret-key
```

The api and the worker both read it. The database holds only ciphertext, so
a dump or a backup alone does not give the passwords away; keep the key out
of the backups of the database it protects.

- **Unset:** Library starts, every household's list stays empty
  (`PUT /api/household/pdf-passwords` answers `503`), and ingest still tries
  `LIBRARY_PDF_UNLOCK_PASSWORDS` for household 1.
- **Malformed** (not 32 URL-safe base64 bytes): Library refuses to start,
  naming `LIBRARY_SECRET_KEY`. The error leaves the value out (no setting's
  value appears in a start-up error), so a mistyped key never reaches the log.
- **Changed:** the passwords stored under the old key no longer decrypt.
  Ingest logs "a stored secret was not read" and tries the rest; nothing
  fails. `library household import-pdf-passwords` refuses to rewrite such a
  list. To rotate the key, each household admin sets the list again after
  the new key is in place (the old key cannot be used alongside the new
  one).
  Mail still reaches each household, because routing matches a digest of the
  address's tag. The stored tokens no longer decrypt, so `library household
  email-token` and the Email-in tab show no address. Store each household's
  address again under the new key with `library household email-token
  --household N --adopt <tag>`, where `<tag>` is what follows the `+` in its
  address, or give it a new address with `--rotate` (§1.7.7).

Upgrading to the release with per-household passwords: set the key, deploy,
then run `library household import-pdf-passwords --household 1` and remove
`LIBRARY_PDF_UNLOCK_PASSWORDS` from the `.env`.

### 1.7.7 Mail-in addresses per household

One mailbox serves every household. Each household's address is the
mailbox's own with the household's token after a `+`
([ingestion.md](ingestion.md), "Household: each has its own address"). Two
settings turn it on, beside the secret key (§1.7.6):

| Variable | Default | Meaning |
|----------|---------|---------|
| `LIBRARY_EMAIL_ADDRESS` | unset | The mailbox's plain address, `local@domain`, without a `+tag`. Unset, every message is filed in `LIBRARY_EMAIL_HOUSEHOLD_ID`, as before, and the worker warns at each poll: deprecated, and removed in the release after multi-household mail ships. |
| `LIBRARY_EMAIL_REJECTED_FOLDER` | `Library/Rejected` | Where mail no household takes is moved. Create it in the mailbox. |

With `LIBRARY_EMAIL_ADDRESS` set, the worker does not poll until the
operator's household (`LIBRARY_EMAIL_HOUSEHOLD_ID`) has its address. Each
poll until then logs `email poll skipped: household N has no mail-in address
yet` and leaves the mailbox untouched, so mail waits rather than being
rejected. This covers the gap in the upgrade below, and a new instance:
give household 1 its address before anything else
(`library household email-token --household 1`).

Upgrading an instance that already receives mail at a plus-address:

1. Create the Rejected folder in the mailbox.
2. Set `LIBRARY_EMAIL_ADDRESS` and `LIBRARY_SECRET_KEY` in the `.env`, and
   restart the api and the worker. From here the worker's polls wait.
3. Keep the address in use: `docker compose exec worker library household
   email-token --household 1 --adopt <tag>`, where `<tag>` is what follows the
   `+` in the address mail is forwarded to today. It prints the address. Run
   it on the server only: the tag picks the household, so it belongs in no
   file, commit or ticket. The next poll routes the mail that waited.
4. Move the sender allowlist: `docker compose exec worker library household
   import-email-senders --household 1`, then remove
   `LIBRARY_EMAIL_ALLOWED_SENDERS` from the `.env`. Until it is removed the
   list still counts for household 1, so this step can come at any time.

`library household email-token --household N` prints any household's
address, making one if it has none; `--rotate` makes a new one, and the old
one keeps working for 7 days.

Rolling back past migration 0061 drops both tables: every household's
address and allowed senders go. Upgrading again gives each household a new
address when it is next read, so members must forward to the new one;
household 1 can `--adopt` its tag again, and the allowed senders must be set
again. To keep them, restore the pre-upgrade dump instead (§1.7).

### 1.7.8 Storage quotas

Each household may keep at most `LIBRARY_HOUSEHOLD_STORAGE_QUOTA_BYTES` of
stored originals (default 5 GB) and `LIBRARY_HOUSEHOLD_DOCUMENT_QUOTA`
documents (default 10,000; the operator's choice, 2026-12-04), its trash included; `0` is no limit
([admin.md §1.1.7](admin.md)). Migration 0063 gives household 1, the
operator's own, no limit, so the archive that was there before is never
refused. Every other household gets the defaults until the operator sets its
own with `PATCH /api/admin/households/{id}/storage-quota`.

After the upgrade, record the size of every document filed before sizes were
kept; until then they count as 0 bytes:

```
docker compose exec worker library storage backfill-sizes
```

It reads each such document's original and prints how many it sized, and the
ids of any whose file is missing (they stay unsized). It is safe to run again.

### 1.7.9 The tenancy contract (migration 0082)

The last step of moving to households: every image from this release on
writes each row's household itself, so what was kept for the image before
households goes.

- **Before upgrading,** `library storage adopt-legacy --check` must exit 0
  (§1.7.4): this release reads no file from the legacy layout, and the api
  and the worker refuse to start while one is left.
- **No row is filed into household 1 for want of a household.** The 34
  `household_id` columns that defaulted to 1 now default to the household of
  the transaction. An `INSERT` written by hand in `psql` must name
  `household_id`, or `SET LOCAL app.household_id = '<h>'` first; without
  either it fails with `null value in column "household_id"`.
- **The 28 single-column foreign keys between household tables are dropped.**
  Each composite one (migration 0047) already checked the same reference and
  its household too. The upgrade refuses, and changes nothing, if a
  composite key is missing.
- **Waiting jobs.** A household task's job must now name its household. The
  upgrade gives every `todo` or `doing` one that does not the household of
  its document, held email or export, and logs a count per task. A `todo`
  job whose row is gone is cancelled, with one WARNING line each
  (`0082: cancelled job <id> (<task>): the row it acts on is gone`). Neither
  stops the upgrade, so the queue need not be drained first. A job queued
  without a household after that, by the previous image still running while
  the upgrade does, fails at once with `JobHouseholdMissingError` and is not
  retried; queue the work again (reprocess the document).
- **`library user add`** needs one of `--new-household NAME`,
  `--household-of USER` or `--household ID`; on a new install the first
  household is `--household 1`.

**Rolling back.** Downgrading to 0063 puts back the single-column keys and
`DEFAULT 1`, at any time. Going further back, past 0052, recreates the
instance-wide uniques, which fails once two households hold the same sender
name, tag slug, file and so on: the whole downgrade is one transaction, so it
then changes nothing. Past that point, restore the pre-upgrade dump (§1.7).

## 1.8 Troubleshooting

- **Document stuck in `received`/`ocr`** — check the queue:
  `GET /api/jobs` (or the UI's job data), `docker compose logs worker`.
  Job rows live in the `procrastinate_jobs` table
  (`docker compose exec db psql -U library -c "select id, status,
  task_name, attempts from procrastinate_jobs order by id desc limit
  20"`). A `failed` document carries the error in its detail-page audit
  trail (`ingestion_events`).
- **OCR slow or low quality** — OCR is CPU-bound; give the LXC cores and
  the worker its 2g `mem_limit`. Tune `LIBRARY_OCR_CONFIDENCE_THRESHOLD`
  (lower = fewer expensive neural retries) and
  `LIBRARY_TEXT_LAYER_MIN_CHARS_PER_PAGE`; behaviour and the measured
  benchmark are in [ingestion.md](ingestion.md) and
  [benchmarks/260610-ocr-benchmark.md](benchmarks/260610-ocr-benchmark.md).
- **Password-protected PDF failed** — an encrypted PDF whose password is
  not in its household's PDF passwords (none by default, so out of the box
  every encrypted PDF fails this way) fails at OCR. A household admin adds
  the password (`PUT /api/household/pdf-passwords`, which needs
  `LIBRARY_SECRET_KEY`, §1.7.6); new uploads unlock at ingest, and existing
  failures are unlocked in place by `library sweep-encrypted` (dry-run
  first — [ingestion.md](ingestion.md), "Unlocking encrypted PDFs").
- **Extraction skipped** — the document's audit trail says why:
  `missing_api_key` (set `LIBRARY_ANTHROPIC_API_KEY`), `disabled`
  (`LIBRARY_EXTRACTION_ENABLED`), `budget` (raise
  `LIBRARY_EXTRACTION_DAILY_BUDGET_USD` or wait for the next day, at midnight in
  Amsterdam),
  `household_budget` (the household's monthly AI cap is used up: raise it with
  `PATCH /api/admin/households/{id}/ai-cap` or wait for the next month; with
  `"period": "day"` its daily cap, which only the database changes, and it
  starts again at midnight in Amsterdam; the
  daily budget backfill re-queues the document once the household is under
  its cap), `input_unusable`/`file_too_large`. Re-run per document with
  `POST /api/documents/{id}/extract` (or the detail page's button).
- **Cannot log in over plain HTTP** — the browser is dropping the
  `Secure` session cookie. Browsers use the HTTPS origin (§1.5); production
  keeps the cookie `Secure`. Set `LIBRARY_COOKIE_SECURE=false` only on a
  local test stack.
- **Inbox folder ignores files on a NAS mount** — inotify does not
  cross NFS/SMB: set `LIBRARY_INBOX_FORCE_POLLING=true`
  ([ingestion.md](ingestion.md), "Syncthing / NAS notes").
- **Inbox folder not watched, or the email poll skipped** — the worker log
  says `the inbox folder is not watched: LIBRARY_INBOX_HOUSEHOLD_ID is
  N, and there is no household N`, or, at every poll, `email poll skipped:
  LIBRARY_EMAIL_HOUSEHOLD_ID is N, and there is no household N`. Set the
  variable to an existing household's id, or unset it for household 1, and
  restart the worker (§1.1.2). Files and messages wait where they are until
  then.
- **The email poll is skipped: no mail-in address yet** — with
  `LIBRARY_EMAIL_ADDRESS` set, the worker waits until the operator's household
  has its address. Run `library household email-token --household N` (with
  `--adopt <tag>` to keep a plus-address in use) for the household
  `LIBRARY_EMAIL_HOUSEHOLD_ID` names (§1.7.7).
- **Mail lands in the Rejected folder** — the worker log says why, per
  message uid: `routes to no household (<reason>, by <header>)`. `unknown_token`
  is an address no household has, or one rotated out more than 7 days ago;
  `no_token` is mail that names only the mailbox's own address, without a
  `+tag`, in every recipient header; `ambiguous` names two households'
  addresses, or the bare address beside one, in the header that decided; `household_closed` is a
  household being erased ([runbooks/email-triage.md](runbooks/email-triage.md)
  §3).
- **Healthcheck failing on `worker`** — almost always the database
  connection (the check is exactly "import + connect"): check `db`
  health and `LIBRARY_DATABASE_URL` in `.env`.
- **api or worker exits at startup with `Library cannot start:`** — the
  database role check refused the configured roles (§1.1.3). The line names
  the variable: `LIBRARY_DATABASE_URL` connects as a superuser or a
  `BYPASSRLS` role, or, for the worker, `LIBRARY_SYSTEM_DATABASE_URL` (or,
  when it is unset, `LIBRARY_DATABASE_URL`) connects as a role without
  `BYPASSRLS`, or the database did not answer within 5 seconds. Fix the URL in `.env`, or bring
  the database up, and the container starts on its next restart.
- **`password authentication failed for user "library_app"` or `role
  "library_app" is not permitted to log in`** — the role has no login or a
  different password from the one in the URL. Check that `db-roles` exited
  0 (`docker compose ps -a db-roles`, `docker compose logs db-roles`) and
  that `DB_APP_ROLE_PASSWORD` matches the password in
  `LIBRARY_DATABASE_URL` (§1.1.1). The same applies to `library_system`.
