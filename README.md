# Library

A self-hosted document archive for one or more households — a faster, more
flexible take on paperless-ngx. Library ingests scans, photos and digital documents
(PDF, JPG, PNG, HEIC, TIFF, text), digitises them with a routed OCR
pipeline (Tesseract for scans, neural OCR for photos), enriches them with
structured metadata via the Claude API (kind, sender, recipient, dates,
amounts, tags, summary), and makes everything searchable in Dutch and English.

**Status: v0.1.0 — feature-complete first release.** Everything below
works today (see [`CHANGELOG.md`](CHANGELOG.md) for notable changes and
[`docs/architecture.md`](docs/architecture.md) for the design):

- **Ingestion from anywhere:** web upload (camera-friendly on mobile), a
  watched consume folder (Syncthing/scanner drops), email-in (IMAP polling
  of attachments and message bodies, with LLM triage that holds
  not-library-worthy mail in a reviewable queue), in-app note authoring
  (markdown, edited in place with version history), REST, MCP, and a
  paperless-ngx importer.
- **Routed OCR:** born-digital PDFs keep their text layer; scans go
  through OCRmyPDF/Tesseract (`nld+eng`, searchable-PDF output); photos
  get OpenCV perspective correction + RapidOCR; a confidence gate retries
  weak results on the other engine.
- **Claude metadata extraction:** structured outputs (Haiku 4.5,
  escalating to Sonnet 4.6 on low confidence) fill kind, sender, recipient,
  title, summary, dates, amounts, language and tags — with a daily budget cap,
  full provenance, and user edits always winning.
- **Search:** Postgres FTS with both Dutch and English stemming,
  websearch syntax, filters, ranked snippets.
- **Spending charts:** ask "how much am I spending on X" in plain
  language, save it as a chart, and keep it answerable as new documents
  arrive. Stacked bars per week/month/quarter/year, split by category or
  sender, in a display currency of your choice — with a footer that
  accounts for every amount the total did *not* count (excluded, undecided,
  unconvertible) so nothing goes missing silently, and drill-through from
  any bar or any footer count to the documents behind it, where labels and
  payment merges can be corrected in place. See
  [`docs/spending-view.md`](docs/spending-view.md).
- **Web app:** Vue 3 SPA on Library's design system, "Quiet", shared with
  Family Finances (Tailwind 4, self-hosted Inter, violet for actions, cards
  without outlines, light and dark themes from one set of tokens; see
  [`docs/brand.md`](docs/brand.md)). Installable on iOS/Android, responsive
  to 320px.
- **Live jobs & notifications:** a Jobs view of current and historical
  background work, a navbar running-jobs indicator, and toasts when a
  document finishes — pushed live over Server-Sent Events (no polling).
  Each user can also opt into **Pushover** push notifications (their own
  credentials, owner-targeted, per-event toggles for success, errors,
  needs-review, duplicates and held emails). A push names the sender, type,
  amount and dates, and can carry a picture of the first page. See
  [`docs/jobs-and-notifications.md`](docs/jobs-and-notifications.md).
- **Households:** each account belongs to one or more households, as
  owner, admin, member or viewer, and a household sees none of another's
  documents or settings. Members invite members and switch households; each
  household has its own mail-in address, monthly AI cap and storage quota,
  and its owners can export or erase it. Public signup is built and off. See
  [`docs/architecture.md`](docs/architecture.md) §1.5 and
  [`docs/admin.md`](docs/admin.md).
- **Interfaces:** cookie/bearer-authenticated REST API (OpenAPI at
  `/docs`) and an MCP server at `/mcp`, so LLM clients can search, read
  and ingest documents — see [`docs/mcp.md`](docs/mcp.md).

## Stack

- **Backend:** Python 3.13, FastAPI, SQLAlchemy 2 (async), PostgreSQL 17,
  Procrastinate (Postgres-native job queue) — managed with [uv](https://docs.astral.sh/uv/)
- **Frontend:** Vue 3 + TypeScript, Vite, vue-router, Pinia, Tailwind 4 on the
  design system in [`brand/design-system/`](brand/design-system/) — see
  [`docs/brand.md`](docs/brand.md) and [`docs/frontend.md`](docs/frontend.md)
- **Deployment:** Docker Compose (api + worker + db; the api image also
  serves the built frontend); images published to
  `ghcr.io/johnmathews/library`

### Naming: there is no separate frontend container

One container — called `api` in this repo's compose file and
**`library-webserver`** in the production stack — serves *three* things
on one port: the compiled Vue web app, the REST API (`/api`), and the
MCP server (`/mcp`). "Webserver" names its **role** (the HTTP-facing
half of the app, alongside `worker` and `db`), not a feature list: the
SPA is just static files FastAPI serves same-origin, which is what keeps
cookie auth simple and CORS nonexistent. So when looking for "the
frontend", "the API", or "the MCP server" — they are all the same
container.

## Quickstart (production)

Follow [`docs/deployment.md`](docs/deployment.md) — clone, `cp
.env.example .env`, `docker compose up -d --build`, create a user with
`docker compose exec worker library user add … --household 1`, log in on
`:8000`. The
guide covers the Proxmox-LXC walkthrough, reverse proxy, backups,
upgrades, and troubleshooting.

## Development

```bash
# Backend: API on :8000
uv sync
make dev

# Frontend: Vite dev server on :5173, proxies /api to :8000
cd frontend && npm install && npm run dev

# Everything via Docker (db + migrate + api + worker, commit stamped into the image)
make up          # `make down` to stop

# ...or the full stack including the embedder for semantic search.
# Note: no arm64 image exists for it, so this does not work on Apple Silicon.
docker compose up --build
```

Run the checks CI runs:

```bash
make lint test                      # backend, docs stamps and the design-system gate
cd frontend && npm run lint && npm run type-check && npm run test:unit
```

## Documentation

Project documentation lives in [`docs/`](docs/), indexed in
[`docs/README.md`](docs/README.md) — architecture, deployment, API, MCP,
ingestion, frontend, the brand and design system
([`docs/brand.md`](docs/brand.md)), admin role & views, jobs &
notifications, paperless migration, and the OCR benchmark. Operational
runbooks live in [`docs/runbooks/`](docs/runbooks/) — e.g. the
[deploy runbook](docs/runbooks/deploy.md) (`make deploy` verifies the
automatic deploy). The development
journal (decisions, progress, context) lives in [`journal/`](journal/).
