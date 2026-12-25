# Jobs view & live notifications

**Status:** active. **Last updated:** 2026-12-25 (§1.2.3: `demo_reset` runs at 08:07 UTC, by day). Before that, 2026-12-23 (§1.5.2: a document with no owner is told to every member of its household, and a refused inbox file sends a push). Before that, 2026-12-22 (§1.5.3, new: a document push carries the sender, type, amount, dates, addressee and summary, and an optional picture of the first page; the sections after it moved down one). Before that, 2026-12-05 (§1.2.5's retry list names `demo_reset`, ten tasks). Before that, 2026-12-05 (§1.2.3: `demo_reset`, the tenth periodic task, ninth in `library.jobs`). Before that, 2026-12-04 (finished jobs are deleted after 30 days by `prune_finished_jobs`, the ninth periodic task; an open event stream ends within one check of sign-out, revocation, expiry or a disabled user, and the check runs on time while events flow; earlier the same day: polled mail routed by plus-address, `purge_signups`, system-task visibility in the jobs list). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, §1.2.3's `demo_reset` time read against `jobs.py`, with `tests/test_demo_reset.py` passing. Before that, 2026-12-23 — method: partial, §1.5.2 read against `_document_recipients` and `dispatch_inbox_refused_notification` in `notifications.py` and `_tell_refused` in `inbox.py`, with `tests/test_notification_members.py`, `tests/test_notifications.py` and `tests/test_inbox.py` passing. Before that, 2026-12-22 — method: partial, §1.5.3 read against `notifications.py` and `thumbnails.py`, with `tests/test_notifications.py` and `tests/test_thumbnails.py` passing. Before that, 2026-12-05 — method: partial, §1.2.5's retry list read against `jobs.py`'s periodic decorators and `accounts/tasks.py`; before that, 2026-12-05: partial, §1.2.3's count and item 8 and §1.2.5's item 3 read against `jobs.py` (`demo_reset`) and `demo/reset.py`, with `tests/test_demo_reset.py` and `tests/test_jobs_pipeline.py` green. Before that, 2026-12-04, full read against `jobs.py` (fair priorities included), `job_retention.py`, `api/jobs.py`, `api/events.py`, `events_broker.py`, `notifications.py`, `email_ingest.py`, `accounts/tasks.py`, `config.py` and migration 0082.

How Library surfaces background work to the user: a **Jobs view**, **toasts**,
and a **navbar running-jobs indicator**, all fed by a live Server-Sent Events
stream. For the API contract see [api.md](api.md) §1.8 / §1.8.5; for the
worker→api bridge see [architecture.md](architecture.md) §1.4.1.

## 1.1 What the user sees

1. **Navbar indicator.** While any document is processing, a spinning indicator
   with a count badge appears in the header. Its dropdown lists the in-flight
   documents (title + current stage) and links to each document and to the Jobs
   page. It disappears when nothing is running.
2. **Toasts.** When a document finishes, a toast is raised — a green “Document
   processed” on success, a red “Processing failed” on failure (errors stay until
   dismissed; successes auto-dismiss). Each links to the document. Toasts cover
   the **document-processing lifecycle only**; other job types stay quiet.
3. **Jobs view (`/jobs`).** A dashboard of background jobs as a **single ordered
   table** — active (queued/running) rows sort to the top and carry a spinner,
   finished rows follow in the server's order. There is no Active/Recent split
   and no Started column: the columns are `document, task, status, finished,
   duration, cost, error`, with `started_at` used only to compute **duration**.
   The task name (humanised from the Procrastinate `task_name`, e.g. *Poll email
   inbox*) makes document-less **system tasks** legible. It refetches on **every** document event (not only terminal
   ones) and on every filter change. Three controls sit above the table: a
   **Show system tasks** checkbox (`include_system`), a **Task type** filter
   (options from `GET /api/jobs/task-names`) and a **Document** filter, which
   switches the server into that document's uncollapsed history. Both filters
   are URL-query-backed, so a filtered view is deep-linkable. The view lists
   the jobs of the household worked in only (§1.2.4); system tasks belong to
   no household, so **Show system tasks** lists them for the operator alone.
   The table has a
   **Columns** visibility menu (`[data-testid="jobs-columns-button"]`) —
   toggling a column persists to `localStorage['library:jobs-columns']` (merged
   over defaults, so new columns keep their default visibility); widths are
   fixed via `table-fixed` + a `<colgroup>` (`clamp()` for the document and
   error columns, fixed `rem` for the rest) so the Document column no longer
   dominates the row. It is **responsive**: the table from the `sm` breakpoint up
   (`hidden sm:block`) and a card/tile list below it (`sm:hidden`) — the cards
   lead with Document + Status and render the remaining *visible* columns as a
   meta grid (mirroring the journal-insights webapp convention).

## 1.2 How it works

1. **Emit (worker).** Each pipeline transition and failure emits a Postgres
   `NOTIFY` on `library_doc_events` (`library.jobs.notify_document_event`),
   best-effort so a notify failure never fails the job. The payload names the
   document's household (`household_id`).
2. **Stream (api).** A single process-wide `EventsBroker`
   (`library.events_broker`) holds *one* asyncpg `LISTEN` connection for the
   whole process lifetime and hands each notification to the in-process queue
   of every connected client **in the event's household** (§1.2.4).
   `GET /api/events` (`library.api.events`) registers a queue on connect for
   the request's household, relays each payload it receives as an SSE
   `document` event, and unregisters on disconnect — no per-client Postgres
   connection. Authenticated by the session cookie (a GET is CSRF-safe), with
   ~15 s keep-alive pings and `X-Accel-Buffering: no` to defeat proxy
   buffering.
3. **Consume (frontend).** The `jobs` Pinia store
   (`frontend/src/stores/jobs.ts`) opens one `EventSource`, seeds an initial
   snapshot from `GET /api/jobs`, tracks in-flight documents, reconnects with
   capped exponential backoff, and routes terminal events to the generic
   `notifications` toast store. The store is connected once in `DefaultLayout`
   (so it runs only for authenticated routes) and torn down on sign-out.

### 1.2.1 Crash recovery (stalled-job sweeper)

A hard-killed worker (OOM/`SIGKILL`/redeploy mid-stage) leaves its in-flight
`process_document` job in `doing` with the document stranded in a non-terminal
status — no exception fires, so nothing re-queues it. The periodic
`library.jobs.sweep_stalled_jobs` task recovers these: it re-enqueues
`process_document` jobs whose worker heartbeat has gone stale (see
[ingestion.md](ingestion.md), "process_document — pipeline"). The pipeline
resumes idempotently, so a recovered document simply continues from where it
died and eventually reaches `indexed`. This is why the Jobs view needs no manual
requeue button for the common crash case.

The resume **re-runs the stage the document is sitting in**. A document's
`status` records the stage that was *entered*, not one that completed — the
transition is committed and `NOTIFY`d before the stage's work runs, which is
exactly what makes the live progress signal above possible ("now doing X"). The
flip side is that a hard kill mid-stage leaves the status advanced and the work
undone, so the resume must redo the entered stage rather than skip past it;
otherwise a document killed inside OCR would sail to `indexed` with no text and
report success. Every stage hook is written to tolerate that re-run, and the
stages that call Anthropic (extract, markdown, the repair pass, matter
classification) each carry a completion guard so a recovered document re-runs
without being billed twice — the recovery shows up as an `already_extracted` /
`already_generated` skip in the document's events rather than a second charge
(see [ingestion.md](ingestion.md), "process_document — pipeline").

### 1.2.2 Recently-Deleted purge job

`library.jobs.purge_deleted_documents` is a daily periodic task (small hours)
that completes the soft-delete lifecycle: it hard-deletes documents whose
`deleted_at` is older than `LIBRARY_DELETED_RETENTION_DAYS` (default 30),
removing the row (chunks, comments, pages, events, note versions, and
tag/project links cascade at the DB level) and unlinking the on-disk
original and derived artifacts under the document's household's root. File
unlink is safe and unconditional because each household has a storage root of
its own and `documents.sha256` is unique within a household: exactly one row
references each stored file, and another household holding the same bytes has
its own copy under its own root. The
task is gated by `LIBRARY_DELETED_PURGE_ENABLED` (default on): with it off,
soft-deleted documents stay in the Recently-Deleted area indefinitely and remain
restorable. See [api.md §1.6](api.md) for the delete/restore/list endpoints.

### 1.2.3 Periodic tasks and households

Each document job runs in its document's household (see
[ingestion.md](ingestion.md), "Households in jobs"). The nine periodic tasks
in `library.jobs` and `purge_signups` in `library.accounts.tasks` work across
every household, or in none, so none of them runs in one:

1. `purge_deleted_documents` and `backfill_budget_skipped` read and write
   through `library.tenancy.system_session()`: a session on the system role
   (`LIBRARY_SYSTEM_DATABASE_URL`, [deployment.md §1.1.1](deployment.md)) that
   carries no household. The budget backfill reads each document's household
   with its id and queues that document's `extract_document` and
   `markdown_document` jobs with it. It works per household: a document
   skipped for the instance's daily budget (`reason: budget`) is queued again
   whatever its household, and one skipped for its household's monthly AI cap
   (`reason: household_budget`, [llm-backends.md §9.3](llm-backends.md)) only
   once that household is under its cap again. A matter classification the
   cap skipped is queued again too, as `classify_document_matters`, once the
   household is under its cap; facet labelling and the repair pass are not
   (llm-backends.md §9.3 says why).
2. `poll_email_inbox` gives the mail poll a session factory on the system
   role. With `LIBRARY_EMAIL_ADDRESS` set, each message is routed to the
   household whose plus-address it was delivered to, or moved to the Rejected
   folder; with it unset (deprecated), every message is filed in
   `LIBRARY_EMAIL_HOUSEHOLD_ID`'s household. Each message's writes run in its
   household, and each `process_document` job it queues names that household
   ([ingestion.md](ingestion.md), "Email-in").
3. `sweep_stalled_jobs` opens no database session of its own. It asks
   Procrastinate for stalled `process_document` jobs and retries them, and a
   retried job keeps its arguments, its household among them.
4. `purge_expired_exports` (daily) and `resume_household_erasures` (hourly)
   read through a system session too. The first deletes household exports
   past their expiry, row and file, and export files whose row is gone. The
   second queues `erase_household` again for each household marked for
   erasure more than ten minutes ago that has no erasure job queued or
   running, so an erasure whose job was lost still finishes.
5. `sweep_llm_reservations` (every five minutes) settles each AI spend
   reservation still `reserved` 36 minutes after it was made, longer than
   any call can run, at its estimate (marked `estimated`), in every
   household, on a system session: the call it held for died with its
   worker or request, or its settle could not be written, and may well have
   been billed, so it keeps counting against the cap and the daily budgets. A
   late answer still settles it at its real cost
   ([llm-backends.md §9.2](llm-backends.md)).
6. `purge_signups` (daily) deletes accounts from signup left unverified for
   seven days, and the signup attempts and spent challenges no limit needs any
   more, on a system session.
   It runs whether or not signup is on ([accounts.md §1.7](accounts.md)).
7. `prune_finished_jobs` (daily, 04:29) deletes every job that finished
   (succeeded, failed, cancelled or aborted) more than 30 days ago, with its
   events, on a system session; waiting and running jobs stay however old.
   The period is a constant (`library.job_retention.RETENTION`), not a
   setting. A job's finish is its latest event, as in Procrastinate's own
   `remove_old_jobs`, which is not used: it sorts every job's events in one
   statement and leaves behind each periodic tick's record in
   `procrastinate_periodic_defers`. This sweep works in batches of 5,000,
   each committed, and then deletes the tick records whose job is gone and
   whose tick is past the 30 days (they only stop two workers deferring the
   same tick, and the deferrer looks back ten minutes).
8. `demo_reset` (daily, 08:07 UTC) resets the public demo while
   `LIBRARY_DEMO_ENABLED` is on, and does nothing while it is off
   (`library.demo.reset`, [admin.md §1.1.8](admin.md)). On system sessions it
   deletes every demo account, waits up to 10 minutes for the demo
   household's running jobs, then resets the household and deletes its
   mail-in tokens and senders in one transaction. The seed that follows runs
   on an app-role session in the demo household, as the seeder requires, and
   queues the archive's thumbnail and embedding jobs in that
   household. It carries a lock and a queueing lock of its own, so a reset
   still waiting is never joined by another. Like every periodic task it does
   not retry; when a job of the household outlasts the wait it fails
   (`DemoResetRefusedError`), so the failure shows on the Jobs page.

Two household jobs come from the household routes, not from documents:
`export_household` (one export's zip file) and `erase_household` (one
household's erasure). Both name their household; `erase_household` carries
a lock per household, so two erasures of one household never run at once,
and requeues itself 30 seconds later while the household still has running
jobs ([architecture.md §1.3.3](architecture.md)). A job of any kind refuses
to start work in a household that is being erased.

When `LIBRARY_SYSTEM_DATABASE_URL` is unset it takes the value of
`LIBRARY_DATABASE_URL`, so these tasks then connect as the rest of the worker
does.

### 1.2.4 Households: the stream, the Jobs view and held mail

Postgres delivers a `NOTIFY` to every listener, and row-level security does
not filter it, so the api does the filtering itself:

1. **The event stream.** The broker keeps each open stream under the
   household its request worked in and gives an event only to the streams
   of the household its payload names. A payload with no household, or one
   that is not JSON, goes to no stream: the broker drops it and logs a
   warning that names neither the document nor its title. The browser's
   snapshot fetch covers the gap.
2. **Switching household.** A stream keeps the household it was opened in.
   A member who switches household gets the new household's events from the
   next stream they open, since every connect resolves the household afresh.
3. **Ended sign-ins and removed members.** Every 30 s each stream checks
   that the sign-in it was opened with still signs its user in (the browser
   session not signed out, revoked by a password change or expired; the API
   token not revoked; the user not disabled), and that the user is still a
   member of its household. It ends when either fails. The check is due by
   the clock, so a stream whose household's events never pause is checked on
   time too. The browser then reconnects, and the request is refused (401)
   if it is no longer signed in, or if the user belongs to no household it
   could use.
4. **Streams per user.** A user holds at most 5 open streams. A sixth ends
   that user's oldest, so a fresh tab always connects while stale streams
   from closed tabs cannot pile up.
5. **The Jobs view.** Procrastinate's tables have no household column and no
   row-level security, so `GET /api/jobs` and `GET /api/jobs/task-names`
   filter on the household each job names in its arguments
   (`args->>'household_id'`). A document job queued before jobs carried a
   household is shown in its document's household. A system task (the email
   poll, the stalled-job sweep, the purge, the budget backfill) names no
   household and no document; only the operator (`users.is_admin`) sees those.
   The plain list shows the operator a system task that failed or is still
   running; **Show system tasks** or a task filter shows the succeeded ones
   too. A document of another
   household, or one that does not exist, gives the same empty history.
   The periodic tasks alone add about 430 jobs a day, and finished jobs are
   kept for 30 days (§1.2.3, item 7), so the table is not small. The list has no index on the
   household argument: it reads every job to collapse them per document
   either way, and on 172,000 jobs (150,000 system tasks, 4,400 documents) an
   expression index on `args->>'household_id'` made the planner choose a
   slower plan (a member's list 667 ms against 120 ms without it). The
   partial index of §1.2.5 covers waiting jobs only, and the list has no
   condition on the status, so Postgres cannot use it there: on 20,000
   synthetic jobs the list's plan and time did not change with it. The filter
   itself made a member's list faster than the unfiltered one was (120 ms
   against 1,114 ms), since it drops the system tasks before the per-job
   work; the operator's list, which keeps them, took 773 ms.
6. **Held mail and skip traces.** `GET /api/held-emails`, its detail, ingest
   and dismiss, and the recent skips of the email-triage settings
   (`GET /api/settings/email-triage/recent-skips`) read only the household
   worked in; another household's held email answers `404` like an unknown
   one. The email poll works on system sessions, which row-level security does
   not bind, so it names the household itself in every held-mail and
   skip-trace read and write.

### 1.2.5 Fair scheduling across households

One worker runs every household's jobs. Procrastinate takes the waiting job
with the highest priority first, and the oldest first within one priority.
Without ranking, a household that uploads 500 documents would make every other
household wait behind all of them. So `library.jobs.defer_in_household`, the
one place a job is queued, picks each job's priority (`job_priority`):

1. **A household's job** gets minus the number of that household's jobs
   already waiting (`household_backlog`, capped at 1,000,000). A household
   with nothing waiting queues at 0, ahead of every job of a household with a
   backlog, so a single upload is among the first jobs run whatever else is
   waiting. Two backlogs interleave. Exports rank like any other job.
2. **A follow-up keeps its parent's priority.** A job that a household task
   queues in its own household, such as the thumbnail and matter
   classification `process_document` queues, inherits the running job's
   priority instead of reading the backlog. A document's later stages then
   keep the place its first job had. The household tasks are registered with
   Procrastinate's `pass_context` through `_household_task`, which is how a
   running task learns its job's priority.
3. **Periodic tasks** declare priority 100 (`PERIODIC_PRIORITY`): the email
   poll, the sweeps, the purges, the budget backfill, the signup purge and
   the demo reset run on time however much work is waiting. Their own follow-ups, such as the
   jobs the budget backfill queues, rank by backlog.
4. **The erasure** declares priority 50 (`ERASURE_PRIORITY`). It waits for
   its household's running jobs and looks again every 30 seconds (§1.2.3),
   and its fixed priority keeps other households' backlogs from starving it.
5. **A priority given in the options** is kept, and a job in no household,
   such as account mail, queues at the default, 0.

The count reads `ix_procrastinate_jobs_household_todo` (migration 0062), a
partial index on `CAST(args ->> 'household_id' AS bigint)` over waiting jobs
only. Ranking is best-effort: when the backlog cannot be read, the job is
queued at the default priority and a warning names the household and the
error type. A failed count never stops work from being queued.

## 1.3 Scope & non-goals

1. Toasts fire for document processing only — manual re-extract/embed/markdown,
   email polling and importer jobs appear in the Jobs view but do not toast.
2. The Jobs view is read-only: no cancel/retry/requeue actions. Retries are
   automatic where configured — see §1.6, which also says which tasks
   deliberately do not retry.
3. Transport is one-way SSE, not a WebSocket; events are not replayed on
   reconnect — the snapshot fetch covers the gap.

## 1.4 Deployment note

The worker and api must share one Postgres database for `NOTIFY` to cross the
process boundary — the standard compose deployment already wires both to the
same `LIBRARY_DATABASE_URL`. If a reverse proxy is placed in front of the api,
ensure it does not buffer `text/event-stream` responses (the endpoint already
sends `X-Accel-Buffering: no` for nginx).

## 1.5 Pushover push notifications (per-user)

Beyond the in-app toasts (which are session-bound and only visible while the web
app is open), each user can opt into **Pushover** push notifications that reach
their phone/desktop even when Library isn't open. This is a second sink on the
same document events, configured per-user in **Settings → Notifications**
(`PUT /api/settings/notifications`, see [api.md](api.md) §1.10.5).

### 1.5.1 Credentials

Each user supplies their **own** Pushover application token **and** user key
(plus an optional device). There is no server-level Pushover config — register a
free application at pushover.net and paste both values into the settings form.
Credentials are validated against Pushover's `users/validate` endpoint at save
time, so a typo is rejected (`422`) rather than silently dropped. They are stored
in the user's `preferences` JSONB and are **write-only** over the API (the read
model returns only `*_set` booleans). **Threat-model note:** the token/key are
stored in cleartext (they must be re-sent to Pushover, so they cannot be hashed
like API tokens) — consistent with how the app already holds config secrets;
a database compromise exposes them.

### 1.5.2 Events and recipient

Five opt-in event kinds: `document_success`, `processing_error`, `needs_review`
(processed but extraction flagged it low-confidence), `duplicate`, and
`email_held` (an inbound email was held for review instead of filed). A
push goes out whichever way the document came in: upload, inbox folder, email,
API or MCP. A paperless import that reuses paperless's own text is the
exception: it skips the pipeline, so a bulk import sends no success or review
push per document. Who gets it depends on whether somebody is recorded as
adding the document (`uploader_id`):

| The document has | The push goes to |
| --- | --- |
| An owner who is a member of its household | That person only |
| An owner who has left the household | Nobody: they are told nothing about its documents again, and nobody else inherits them |
| No owner, which includes a document whose uploader's account was deleted | Every member of the household |

Each of them gets it only if their own Pushover keys are set and they opted
into that event, and one person's failed push does not stop the next.

A file from the inbox folder has no owner unless
`LIBRARY_IMPORT_DEFAULT_OWNER` names one, so by default the whole household
hears about a scan. Email-in documents belong to a user through their
forwarding addresses (see [ingestion.md](ingestion.md), "Email-in"). The pushes
about an email itself (attachments dropped, email held) go to the user the
sender resolves to, while they are a member of the household the email was
filed into.

On a successful completion each recipient gets **one** push: the `needs_review`
message when the document was flagged *and* they opted into `needs_review`,
otherwise the `document_success` message (if subscribed). Errors go out at
Pushover **high priority** (bypassing the recipient's quiet hours); everything
else at normal priority.

**Dropped email attachments** reuse the `processing_error` opt-in: when an
inbound email has attachments that could not be added, the poller sends an
"Attachments not added" push (high priority) listing the dropped filenames. This
one is **document-less** — the content never became a document — so it resolves
the owner from the email sender directly rather than from a document row (see
[ingestion.md](ingestion.md), "Email-in"). No new opt-in key: subscribing to
`processing_error` covers it.

**Refused inbox files** reuse it too. When the watcher moves a file from the
inbox folder to the failed folder, every member who opted into
`processing_error` gets "Inbox file not added" (high priority) with the file's
name and the reason: Library can't read that kind of file (judged by its
contents, not its name), it is too large, it was deleted from Library before,
or the household's storage is full. Two cases send nothing: the household is gone or being erased, or the
extension is not one Library reads, in which case the file stays where it is.

**Held emails** get their own dedicated opt-in key, `email_held`: when the
poller holds an inbound email for review instead of filing it (see
[ingestion.md](ingestion.md), "Held for review"), a normal-priority push
("Email held for review", deep-linked to the `/held-emails` queue) goes to the
owner resolved from the sender — also document-less, at-most-once per hold
(the skip-if-exists retry path never re-notifies). A held email deliberately
does **not** fire the attachments-dropped push: the held queue and this event
are its surface. Normal priority because a hold is review work, not an error.

### 1.5.3 What a document push says

The bold line is the document's title (its filename, or its number, when it
has none), with the problem in front of it when there is one: `Needs review:`,
`Processing failed:` or `Duplicate:`. Below it, one line per subject:

```
Energy bill December
From Voorbeeld B.V. · Invoice
€131.40, due 14 Jan 2027
Dated 5 Dec 2026 · For J. Jansen
The energy bill for December.
```

- **Missing details are left out.** With none at all, the push says one plain
  sentence about the event, because Pushover refuses an empty message.
- **The amount says what it is** (`amount_kind`): `paid`, `refund`,
  `cover limit`, `balance` or `estimate`. A sum to pay carries no word, and a
  paid document shows no due date.
- **The last line is the document's summary.** The title is cut at 250
  characters and the message at 1024, Pushover's limits.

**The picture.** `include_image` ("Include a picture of the first page") is off
until the user ticks it, because the page is uploaded to Pushover. Pushover
[says](https://pushover.net/api) it deletes an attachment once the
device has downloaded it.

- The worker renders the first page when it sends the push: a JPEG about
  1000 px wide, and only the top of a very long page. It cannot use the stored
  thumbnail, because that job usually runs after the push has gone.
- A `duplicate` push reuses the stored thumbnail. It is often sent by the web
  server, which should not run the PDF renderer.
- Plain text and notes have no picture. If the page cannot be rendered, or
  Pushover refuses the picture, the push goes out as text.

### 1.5.4 Where it fires (`library.notifications`)

`document_success` / `processing_error` / `needs_review` are dispatched from the
**worker** at the pipeline's terminal transition (`library.jobs.advance_pipeline`).
`duplicate` is dispatched at **ingest time** from
`library.ingest._duplicate_result` — the shared exit both duplicate paths in
`ingest_file` return through — because a duplicate never enters the worker
pipeline. The document-less
**attachments-dropped** push fires from the **email poller**
(`dispatch_attachments_dropped_notification`, once per message with drops, only
after the message's successful Processed move), and the document-less
**email-held** push (`dispatch_email_held_notification`) fires from the same
poller after a fresh `held_emails` row commits. The document-less
**refused-file** push (`dispatch_inbox_refused_notification`) fires from the
**inbox watcher**, once the file is in the failed folder. All
are **best-effort**: the Pushover HTTP call (async `httpx`) runs after the
relevant state is committed, and any failure is logged and swallowed — it can
never fail a job, an upload, or a poll.

### 1.5.5 Deep-linking pushes to the document

Set `LIBRARY_PUBLIC_BASE_URL` to the web app's public URL (no trailing slash,
e.g. `https://library.example.com`) to make every push carry a link straight to
what it refers to. The dispatcher attaches it as Pushover's supplementary URL:
for the **document-scoped** pushes that is `url_title` "Open in Library"
pointing at `{LIBRARY_PUBLIC_BASE_URL}/documents/{id}` — so tapping the
notification on your phone opens that document in the app. The three
document-less pushes link elsewhere: attachments-dropped and refused-file use
"Open Library" (the app root), and the held-email push uses "Open held emails", pointing at
`{LIBRARY_PUBLIC_BASE_URL}/held-emails`.

When the variable is **unset** the feature silently no-ops: notifications still
go out, but without a link. Because that looks like a bug ("my notifications
have no link"), the API logs a one-line `WARNING` at startup whenever it is
unset. Set it on the live host (the deployment's env/compose file) to turn the
links on — no other configuration is required, the linking code is always on.

## 1.6 Retry policy

Procrastinate does **not** retry by default: an unhandled exception marks a job
`failed` permanently, so a single network blip (an Anthropic rate limit, a
restarting embedder, a Postgres failover) would lose the work.

Tasks that depend on a network service carry `retry=TRANSIENT_RETRY`
(`library.jobs`), and so do `export_household` and `erase_household`, which
are idempotent and would otherwise lose their work to a dropped database
connection: five attempts with exponential backoff (~4s, 8s, 16s, 32s, so
roughly a minute in total), which covers a container restart or a failover
window without keeping a genuinely broken job alive for hours.

`retry_exceptions` is an **allowlist**, and that direction is the design. A
denylist would retry anything not yet thought of, so a deterministic bug — a
`ValueError`, an unsupported MIME type, a parse failure, a pydantic
`ValidationError` — would burn all five attempts and land in `failed` a minute
later with the identical error. With an allowlist those fail on the first
attempt, which is faster *and* more truthful. The allowlist is: Anthropic
`APIConnectionError`/`APITimeoutError`/`RateLimitError`/`InternalServerError`
(deliberately not `APIStatusError`, which would include 4xx), `httpx.TransportError`
(not `HTTPStatusError`, which is not a subclass of it), SQLAlchemy
`OperationalError` and `InterfaceError`, and `EmbeddingError`.

`DBAPIError` is deliberately **excluded** despite being the obvious "database
problem" class: it is the parent of `IntegrityError`, `DataError`,
`ProgrammingError` and `NotSupportedError`, so allowlisting it would retry
constraint violations and SQL bugs — exactly what an allowlist exists to
prevent.

Two groups do not retry:

- **`generate_thumbnail`** — a deterministic render of one file. A failure means
  a bad file, not bad luck, so retrying repeats the same outcome. It is
  best-effort by design.
- **The ten `@job_app.periodic` tasks** (`sweep_stalled_jobs`,
  `backfill_budget_skipped`, `purge_deleted_documents`, `poll_email_inbox`,
  `purge_expired_exports`, `resume_household_erasures`,
  `sweep_llm_reservations`, `prune_finished_jobs`, `demo_reset`, and `purge_signups` in
  `library.accounts.tasks`) — the next scheduled
  tick *is* the retry. `poll_email_inbox` additionally carries
  both `queueing_lock` and `lock`, so a retry would be a second recovery
  mechanism racing the schedule for no gain.

Every task in `library.jobs` is pinned to an explicit decision by
`tests/test_jobs_pipeline.py::test_retry_policy_per_task`, and a new task with no
entry fails `test_retry_policy_per_task_is_complete`. That matters because
Procrastinate's silent default makes an *omitted* decision indistinguishable
from a considered "no".

### 1.6.1 Deferrals that fail before the job exists

A retry policy cannot help when the `defer_async` call itself fails — there is
no job to retry. **Two** follow-up jobs are deferred best-effort after their
document's own work has committed (thumbnail and matter classification), and a
queue error there must never strand an already-processed document in `failed`.
`_defer_best_effort` logs a warning and also records a **`job_defer_failed`**
ingestion event carrying the task name and the
error, so the loss appears on the document's own timeline and is queryable.
Recording the event is itself guarded — noting a loss must not become a larger
one by failing the document.
