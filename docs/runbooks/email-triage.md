# Email triage: reading the decision trace

**Status:** active. **Last updated:** 2026-12-04 (§2: the trace line names the message by its uid, never its subject or sender, and the routing line before it names the token's row; §3: mail routed to no household; the `sender_unknown` row: the reason names no sender). Earlier, 2026-12-03 (§4 and §6: the held queue and the recently skipped items show the household worked in only; the SQL queries name it).
**Last verified:** 2026-12-04 — method: partial, §2's format and examples, §3 and the `sender_unknown` row read against `_log_selection_trace`, `_route_message`, `_reject_message` and the allowlist hold in `email_ingest.py`, with `tests/test_email_plus_address.py` (no subject, sender or token in the log) passing. Earlier, 2026-12-03: partial, scoped to §4's held-queue paragraph and §6's skip-trace bullet, re-read against `api/held_emails.py`, `api/settings.py` and `email_ingest.py` (`_persist_held_email`, `_persist_skip_trace`) with `test_held_emails_api.py`, `test_settings_api.py` and the isolation harness run in both passes. The rest carries forward the 2026-08-12 verification (the trace-line format, every verdict and reason token, the four hold verdicts, the `held_emails` and `email_selection_traces` columns, the 20-row limit and every `LIBRARY_EMAIL_*` setting); no mailbox was polled.

"What happened to the email I forwarded?" — the answer is always in the
**decision trace**: one greppable log line per email recording what happened to
every item (`[body, att1 … attN]`), at which stage, and why. This runbook is the
reading guide: the line format, the queries that pull it, and the
action-per-reason table. The selection *rules* themselves (noise gate, substance
gate, LLM label pass, hold-for-review) live in
[../ingestion.md](../ingestion.md), "Email item selection" — this doc only
covers reading the outcome.

## 1. When to use this

Reach for the trace when:

- a forwarded email did not show up as a document (or showed up flagged);
- an email landed in the held queue and you want to know which gate held it;
- a real attachment seems to have been filtered as noise;
- you are tuning the noise/label/hold settings and want to see their effect.

## 2. The trace line

Emitted by `_log_selection_trace` (`src/library/email_ingest.py`), once per
**processed** message and once per **held** message (the hold path traces too,
before the message moves to the Held folder). Format:

```
email-selection uid=<IMAP uid> items=N ingested=a duplicate=b \
  dropped=c filtered=d flagged=e :: <item> | <item> | …
```

The line names the message by its IMAP uid in the folder it was read from,
never by its subject or sender: one log serves every household, and a
message's subject and sender are its household's. Find the message itself in
the mailbox, or its row in the household's held queue or recent skips. The
same holds for every other `email:` log line. The routing line before it says
which household the message went to:
`email: message uid <uid> routed to household <id> (by Delivered-To, token <row id>)`,
where the row id is `household_email_tokens.id`: never the token or a hash of it.

Each `<item>` renders as `name:stage:verdict(reason)`; an item without a
filename renders its kind, e.g. `<body>` or `<email>`. A processed invoice
forward looks like:

```
email-selection uid=412 items=3 ingested=1 \
  duplicate=0 dropped=0 filtered=1 flagged=0 :: \
  bill.pdf:classify:ingested | logo.png:classify:filtered(signature_image) | \
  <body>:body_substance:filtered(not_needed)
```

A **held** email carries one extra item — the whole-email verdict, kind
`email`, stage `email_verdict`, verdict `held`, with the hold reason in
parentheses. A newsletter held by the LLM pass looks like:

```
email-selection uid=413 items=2 \
  ingested=0 duplicate=0 dropped=0 filtered=1 flagged=0 :: \
  banner.png:classify:filtered(signature_image) | \
  <email>:email_verdict:held(marketing newsletter, no document content)
```

Note the counters (`ingested=…flagged=`) count only the five per-item verdicts;
a `held` item shows up in `items=N` and in the item list, not in the counters.

## 3. When there is no trace line

Four kinds of message never reach the trace — grep for their own log lines
instead:

- **Mail routed to no household** (`LIBRARY_EMAIL_ADDRESS` set): an unknown,
  expired or ambiguous token, only the bare dropbox address in every
  recipient header, or a household being erased. It is moved to `LIBRARY_EMAIL_REJECTED_FOLDER` before selection
  runs: `grep 'routes to no household'` for the reason and the header that
  decided, `grep 'rejected ('` for the move. Look at the message in the
  Rejected folder; if it was meant for a household, have that household's
  member forward it to the address their household's Email-in route shows.
- **No message at all, with `LIBRARY_EMAIL_ADDRESS` set**: the poll waits
  until the operator's household has its address, and each poll logs
  `email poll skipped: household N has no mail-in address yet`. Give it one
  ([deployment.md](../deployment.md) §1.7.7); the mail waiting in the
  mailbox is routed at the next poll.

- **Allowlist-rejected mail while holds are off** (`LIBRARY_EMAIL_HOLD_ENABLED`
  or `LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS` false) — skipped before selection
  runs and left in place; each poll logs a per-message WARNING:
  `grep 'not on the allowlist'`. (With both switches on — the default — an unknown
  sender is *held* instead, and the hold path does emit a trace.)
- **Messages whose processing raised** — the error is logged and the message is
  left in place for the next poll: `grep 'failed to process message'`.

## 4. Queries

Plain stdlib logging, so grep and Loki both work:

```
# grep the worker logs
grep 'email-selection' worker.log | grep 'Energy bill'

# Loki (worker job label)
{job="library-worker"} |= "email-selection"

# Was the LLM label pass skipped? (budget/error — fail-open, not a per-item verdict)
{job="library-worker"} |= "email-label" |= "skipped"
```

**What is currently held:** held emails are durable rows in the `held_emails`
table (`status='held'`), each carrying the full trace and the household the
email was filed into — queryable directly, via `GET /api/held-emails`
([../api.md](../api.md) §1.21), and in the web app's `/held-emails` view. The
API and the view show the household worked in only, so a member never sees
another household's held mail. Querying the table directly as the owner role
sees every household's; name the one you mean:

```sql
SELECT id, created_at, sender, subject, verdict, reason
FROM held_emails WHERE household_id = 1 AND status = 'held' ORDER BY created_at DESC;
```

## 5. What each verdict/reason means, and what to do

| verdict(reason) | Meaning | Action |
| --- | --- | --- |
| `ingested` | Filed as a document | none |
| `duplicate` | Content already in the library | none |
| `flagged_ambiguous` | Ingested, LLM thought it might be noise but **no** decoration signal corroborated (a corroborated verdict skips as `llm_noise_corroborated` instead) | check the needs-review queue; verify the doc |
| `filtered(signature_image\|tiny_image\|non_document_type)` | Deterministic noise, quietly dropped | none if truly noise; if a real doc was filtered, lower the threshold or set `LIBRARY_EMAIL_FILTER_NOISE_ENABLED=false` and re-forward |
| `filtered(decoration_image)` | Non-inline image judged decoration by ≥ 2 of the 3 deterministic signals (filename/size/shape — the detail names which fired); quiet | none if truly a logo/banner. If a real doc was skipped: find it under **Settings → Email triage → "Recently skipped items"** (or query `email_selection_traces`), then lower `LIBRARY_EMAIL_FILTER_DECORATION_MAX_BYTES`/`…_MAX_EDGE_PX` (or set `LIBRARY_EMAIL_FILTER_NOISE_ENABLED=false`) and re-forward, or upload the file manually. If the email was *held* (for another reason), *ingest anyway* recovers it directly — the override bypasses the decoration heuristic |
| `filtered(llm_noise_corroborated)` | LLM label pass said `probably_noise` **and** ≥ 1 decoration signal agreed, so it skipped quietly (stage `llm_label`) instead of the usual ingest-and-flag; the detail keeps both judges' reasoning | same recovery as `decoration_image`: locate it via the recent-skips card / `email_selection_traces`, then re-forward with the noise gate off (or thresholds lowered), or upload manually. On a held email, *ingest anyway* can never re-trigger this skip — the override makes no label call |
| `filtered(below_substance:<n>w\|blank\|not_needed\|oversize)` | Body not filed (thin — `<n>w` is the post-strip word count, e.g. `below_substance:8w` / empty / an attachment already won / too large). A body-only `below_substance` mail is *held* instead when `LIBRARY_EMAIL_HOLD_BELOW_SUBSTANCE` is on (the default) | none |
| `dropped(oversize\|unsupported_type\|error)` | Surfaced attachment drop — also on the sibling's `email_siblings_dropped` + a push. (A body whose ingest is rejected renders as `dropped(rejected)`.) | investigate; re-send in a supported form if it was real |
| `held(<LLM reason>)` — row verdict `llm_hold` | The label pass judged the *whole email* not library material (newsletter/marketing/notification); nothing ingested, message moved to the Held folder | open the held queue; *ingest anyway* or *dismiss* |
| `held(below_substance:<n>w)` — row verdict `below_substance` | Body-only mail under the substance gate; instead of quietly filing it away, it waits for review | open the held queue; *ingest anyway* or *dismiss* |
| `held(no attachment or body produced a document)` — row verdict `nothing_ingested` | Every user-facing drop failed and nothing was filed (all-duplicate emails still file to Processed) | open the held queue; fix the cause of the drops, then *ingest anyway* or *dismiss* |
| `held(sender not on the allowlist)` — row verdict `sender_unknown` | Allowlist reject, held when `LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS` is on; the row's `sender` column says who | open the held queue; a household admin adds the sender (`PUT /api/household/email/senders`; without `LIBRARY_EMAIL_ADDRESS`, `LIBRARY_EMAIL_ALLOWED_SENDERS`) and *ingest anyway*, or *dismiss* |
| a trace with `flagged=0` while the LLM pass is on | The label pass was skipped (not a per-item verdict) | look for a `email-label: pass skipped (budget\|error)` log line — raise the budget or accept degradation |

All hold triggers require the master switch `LIBRARY_EMAIL_HOLD_ENABLED` (on by
default); with it off, every trigger reverts to the pre-hold behaviour. Held
messages live in `LIBRARY_EMAIL_HELD_FOLDER` (default `Library/Held`), never in
Processed; a held email also does **not** fire the "attachments couldn't be
added" push (that fires only after a successful Processed move).

## 6. Where the persisted copies live

The log line is ephemeral; three durable copies exist:

- **Documents.** When an email produced a document, the same per-item trace is
  stored as an `email_selection` `IngestionEvent` on each *new* document, and
  the LLM billing as an `email_label_completed` event anchored on the **first
  produced document — new or duplicate** (so an all-duplicate re-send still
  records its spend). The per-item trace renders in the document history's
  **"Email triage"** breakdown (`DocumentHistoryTimeline.vue`); the billing
  event is telemetry — hidden from the milestone timeline, visible under
  **"Show all events"**.
- **Held emails.** A held email produced no document, so its `held_emails` row
  snapshots the full trace in the `trace` column (the `email_selection` event
  shape, plus `label_usage` when the LLM pass billed for the email). The
  `label_usage` cost is not audit-only: it counts toward the daily label
  budget alongside the `email_label_completed` event totals.
- **Skip traces.** Any *processed* email whose trace contains at least one
  skipped item — quiet noise skips (`decoration_image`,
  `llm_noise_corroborated`, …) included — also writes one
  `email_selection_traces` row with the full decision list. The trigger is
  **reason-based**, not verdict-based: the body's bookkeeping skips
  (`blank`/`not_needed`/`below_substance:<n>w`) don't count, or nearly every
  email would write a row; and a *held* email never writes one — its trace is
  already durable on `held_emails` (previous bullet). This covers the
  gap the other two can't: an email whose items were **all** filtered produces
  no document *and* no hold, yet still leaves a queryable row. The household's
  last 20 rows show on **Settings → Email triage → "Recently skipped items"**
  (`GET /api/settings/email-triage/recent-skips`) — check there first when an
  attachment seems to have vanished. Each row carries the household the email
  was filed into (`email_selection_traces.household_id`), and a member sees
  only their household's. The ingest-anyway override writes one
  too when a hard gate still filtered something. Best-effort: a failed write
  logs a warning and never fails the poll.

An email with no skips that produced only duplicates lives only in the log
line; every skip is now durably discoverable without grepping logs.

**Tuning knobs**: the noise-gate, label-pass, and hold settings
(`LIBRARY_EMAIL_FILTER_*`, `LIBRARY_EMAIL_LABEL_*`, `LIBRARY_EMAIL_HOLD_*`,
`LIBRARY_EMAIL_HELD_FOLDER`) are all listed with their defaults in
[../ingestion.md](../ingestion.md), "Configuration".

## 7. Enabling the LLM email verdict

The label pass — the per-item `keep`/`probably_noise` labels **and** the
whole-email `file`/`hold` verdict — is off by default because it spends money.
To enable it:

```sh
LIBRARY_EMAIL_LABEL_ENABLED=true
# LIBRARY_ANTHROPIC_API_KEY must be set — it is already, wherever extraction
# runs (the label pass reuses the same key). Optional knobs (defaults shown):
#LIBRARY_EMAIL_LABEL_MODEL=claude-haiku-4-5
#LIBRARY_EMAIL_LABEL_DAILY_BUDGET_USD=2.0
#LIBRARY_EMAIL_LABEL_BODY_SNIPPET_CHARS=1000
```

All email settings are **env-only** (no admin API), so the change takes effect
only after a **worker container restart**. Expect roughly **$0.002–0.007 per
email** at Haiku pricing (one small call per polled message), hard-capped by
the daily budget — over budget the pass skips and everything files as before
(fail-open). The cap counts **all** billed calls: spend from emails that filed
(`email_label_completed` events) *and* spend from emails that were held (the
`label_usage` in each held row's trace), so a day of nothing-but-newsletters
still stops at the budget. Known residual: a poll retry after a failed
Held-folder move re-bills the label call without recording the second call's
cost (the held row already exists) — a small under-count, itself bounded by
the budget gate.

**Verify** within one poll cycle (`LIBRARY_EMAIL_POLL_MINUTES`, default 10):

1. Worker logs show the pass at work: `grep 'email-selection'` for the traces,
   `grep 'email-label'` for skip lines (`pass skipped (budget|error)` means
   fail-open degradation, not a crash).
2. An email that produced a document records an `email_label_completed` event
   (nonzero `cost_usd`) — visible under the document history's **"Show all
   events"** list (billing telemetry, not a milestone).
3. Send a newsletter to the dropbox: it should appear in `/held-emails` with
   verdict `llm_hold` and the model's reason. A forwarded invoice should file
   normally.
