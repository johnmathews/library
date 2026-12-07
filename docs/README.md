# Documentation

**Status:** active. **Last updated:** 2026-12-07 (§3 lists ADR 0004). Before that, 2026-12-05 (§2 lists all three ADRs). Before that, 2026-12-04 (§2's `testing.md` row: no `STRICT` switch). Earlier, 2026-12-03 (§2 lists the new `accounts.md`). Earlier the same day: §2 lists the new `testing.md`. Earlier, 2026-12-02: §3 links the new `adr/` directory and its first record.
**Last verified:** 2026-12-07 — method: partial, §3's `adr/` row; the four link targets exist. Before that, 2026-12-05 — method: partial, §2's ADR row; the three link targets exist; before that, 2026-12-04: partial, §2's `testing.md` row read against `testing.md` §1.1. Earlier, 2026-12-03: partial, scoped to the new `accounts.md` row of §2; the link target exists. Earlier the same day: partial, scoped to the new `testing.md` row of §2; the link target exists and `uv run python scripts/check_docs.py` accepts the index. No other row changed.

Reference documentation for Library — a self-hosted document archive (FastAPI
backend + Vue 3 SPA, Postgres/pgvector, OCR ingestion, an MCP server, and an
LLM-backed "Ask" feature).

## 1. Start here

New to the codebase? Read in this order:

1. [`architecture.md`](architecture.md) — the shape of the system: modules, data model, how the pieces fit.
2. [`deployment.md`](deployment.md) — how to run it (local and on the live host); see also [`runbooks/deploy.md`](runbooks/deploy.md).
3. [`api.md`](api.md) — the REST surface once the system is running.

Changing anything visual (a screen, a component, a colour, an icon)? Read
[`brand.md`](brand.md) first. A visual change starts as a mockup in
`brand/design-system/mockups/` and waits for the owner's pick before any code.

## 2. Reference docs

| Doc | What it covers |
| --- | --- |
| [`architecture.md`](architecture.md) | System architecture: module layout, data model, subsystems, how ingestion/search/ask fit together. |
| [`deployment.md`](deployment.md) | Building and deploying the container (local dev + the live LXC, `ssh library`), env/config, migrations. |
| [`api.md`](api.md) | The full REST API: every endpoint, method, request/response shape, and query filters. |
| [`ingestion.md`](ingestion.md) | How a file becomes a Document: upload → storage → OCR → extraction → markdown → embedding. |
| [`ask.md`](ask.md) | The "Ask" semantic Q&A feature: hybrid retrieval, the agentic tool loop, citations, metadata writes. |
| [`mcp.md`](mcp.md) | The MCP server at `/mcp`: the tools LLM clients can call to search by keyword or meaning, read, total amounts, fetch files, ingest, write notes, edit and comment on documents, and OAuth sign-in for claude.ai and ChatGPT connectors (and Claude Code). |
| [`llm-backends.md`](llm-backends.md) | The two ways library reaches Claude: metered API vs Claude subscription, which surfaces may use which, the tool lockdown that keeps the CLI's per-call cost to a few hundred tokens, how subscription cost is priced, and the credential runbook. |
| [`observability.md`](observability.md) | What the app measures about itself: OpenTelemetry metrics for Ask (tokens by cache kind, cost, latency, tool-loop depth, input size per model call, errors) and for MCP tool calls (count and latency by tool and outcome, plus one log line per call), the Prometheus and OTLP exporters, and the content-logging guard that keeps document text out of telemetry. |
| [`brand.md`](brand.md) | The brand and design system: the Quiet direction shared with Family Finances, where the design system's source lives, how to change it and regenerate the app's tokens, mockups, the app icon, what each colour means, and the guards that hold the app to it. |
| [`frontend.md`](frontend.md) | The Vue 3 SPA: views, components, stores, the design tokens and role utilities, dark mode, PWA wiring and icons, tests. |
| [`frontend-view-principles.md`](frontend-view-principles.md) | How to build a new view that is consistent the first time: layout, the colour and component vocabulary, form/filter recipes. |
| [`accounts.md`](accounts.md) | An account's email: verification, signing in by email, forgot and reset password, changing it, the mail transports, invite mail, and what keeps tokens and addresses from leaking. |
| [`admin.md`](admin.md) | The admin role and admin views: users, taxonomy (senders/kinds/recipients), currencies, FX rates, business matters. |
| [`jobs-and-notifications.md`](jobs-and-notifications.md) | Background jobs, the Jobs view, live SSE toasts, and Pushover notifications. |
| [`facets.md`](facets.md) | The controlled facet vocabulary that replaced free-form tags: what a facet is, the shipped vocabulary, the closed-set rule and suggestion queue, vocabulary CRUD and its costs, `library label-archive`/`library recipients`, and the REST surface. |
| [`money-facts.md`](money-facts.md) | What an amount means (`amount_kind` and its sign, `reference`) and payment identity: the sign precondition, the rules and the veto that collapse one payment documented as two or more documents into a single count, the `payment_overrides` correction table, `library backfill-amounts`, the known limits, and the REST surface. |
| [`charts.md`](charts.md) | The chart engine: the `spend_facts` relation and the canonical-document rule, spend lines and label inheritance, a rule as a SQL predicate, the two orthogonal axes and the invariant total, per-document-date conversion, the footer's eight categories, drill-through, the two producers of a rule (LLM drafting and the clause editor) and their two different enforcement mechanisms, and the `/api/spending` surface including the preview route. |
| [`spending-view.md`](spending-view.md) | Using the spending charts: the board and the workspace, asking a question in plain language and its three outcomes, reading the footer's three blocks, drilling from a bar or a footer count to the documents behind it, how colour is assigned, editing a saved chart's clauses and split axis, and what the feature still does not do. The user-facing companion to `charts.md`. |
| [`testing.md`](testing.md) | The backend suite's household rules (no row filed in household 1 for want of one, test-side household 1) and the household isolation harness: its own database and twin corpus, the route classes, the ledger that can only shrink, how its probes are proven red, and the `rls` and `bypass` passes. |
| [`migration.md`](migration.md) | Migrating an existing archive from paperless-ngx. |
| [`roadmap.md`](roadmap.md) | Deferred work and forward-looking notes. |

## 3. Sub-directories

- [`runbooks/`](runbooks/) — operational runbooks: the [deploy runbook](runbooks/deploy.md) and the [email-triage runbook](runbooks/email-triage.md) (reading the email decision trace and the held queue).
- [`benchmarks/`](benchmarks/) — performance benchmarks (e.g. the OCR engine comparison).
- [`archive/`](archive/) — superseded docs, kept for their decisions and rationale.
- [`adr/`](adr/) — point-in-time decision records: [open signup and many households](adr/0001-open-signup-multi-household.md), which replaces the single-household authorization model; [the api holds no system role](adr/0002-api-holds-no-system-role.md); [the public demo's throwaway accounts](adr/0003-public-demo-throwaway-accounts.md); and ["added" is when a document entered the archive](adr/0004-added-date-is-archive-entry.md).
- [`superpowers/`](superpowers/) — historical implementation plans and design specs (completed work, kept as a decision record).

The development journal (dated decisions, progress, and context) lives in [`../journal/`](../journal/).
