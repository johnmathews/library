# LLM backends

**Status:** active. **Last updated:** 2026-12-06 (§9.8: `LIBRARY_ANTHROPIC_BASE_URL` points the API-key client at the LLM gateway; §7: the subscription CLI's `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_URL` are blanked). Earlier the same day (§9.7: every API call carries an opaque `metadata.user_id` for the LLM gateway). Before that, 2026-12-05 (§9.3: a household's optional daily cap, `households.daily_ai_cap_usd`, and its `429` wording). Earlier entries are in this file's history.
**Last verified:** 2026-12-06 — method: partial, §9.8 and §7's base-URL bullet read against `config.py` (`anthropic_base_url`), `llm/metering.py` (`new_anthropic_client`, `metered_client`) and `llm/subscription.py` (`build_options`), with `tests/test_llm_base_url.py` seen red without each change and green with it. Earlier the same day, partial, §9.7 read against `llm/metering.py` (`llm_user_id`, `Meter.llm_user`, `MeteredMessages._call`) and its call sites in `api/ask.py`, `api/spending.py`, `extraction/apply.py`, `extraction/repair.py`, `markdown/apply.py` and `matter_classifier.py`, with `tests/test_llm_metering.py`, `tests/test_api_ask.py`, `tests/test_api_spending.py` and `tests/test_extraction_apply.py` green. Before that, 2026-12-05, partial, §9.3's daily-cap paragraph read against `llm/metering.py` (`reserve_in`, `HouseholdBudgetExhausted` with `period="day"`, `skip_detail`, `day_to_date_usd`), `demo/setup.py` (`DAILY_AI_CAP_USD`) and `app.py`'s `429` handler, with `tests/test_llm_metering.py` green. Before that, 2026-12-04, partial, scoped to §9.3 and §9.4: read `llm/metering.py` (`month_start`, `next_month_start`, `instance_spend_today_usd`) and migration 0092, with `tests/test_llm_metering.py` green, and red on a UTC day and month. The rest carries its earlier verification forward (in this file's history).

> **Purpose** — Library can reach Claude two ways: the metered Anthropic
> Messages API, or a Claude subscription via the bundled Claude Code CLI. This
> explains which surfaces may use which, why the batch pipeline may not, and how
> to provision and operate the subscription path.

## 1. The two backends

| | `api` | `subscription` |
| --- | --- | --- |
| Package | `anthropic` | `claude-agent-sdk` |
| Transport | `POST /v1/messages` | Claude Code CLI subprocess |
| Auth | `x-api-key` from `LIBRARY_ANTHROPIC_API_KEY` | OAuth from `.credentials.json` |
| Billed as | Dollars per token | Subscription quota |
| Structured outputs | Yes (`messages.parse`) | **No** |

The second row is the whole mechanism. Subscription access is not a different
credential you can hand to the Messages API — it comes from *being the Claude
Code CLI*. `claude-agent-sdk` bundles that CLI in its wheel and shells out to
it; the CLI reads the OAuth credentials `claude auth login` writes.

An OAuth subscription token sent directly to `/v1/messages` reaches Haiku only —
Sonnet and Opus are refused. Going through the CLI is what unlocks them.

## 2. Which surfaces can use it

**One** — `ask`, the only surface library has that is *not* built on structured
outputs:

| Surface | Environment default | Shipped default |
| --- | --- | --- |
| `ask` tool loop + thread titles | `LIBRARY_ASK_LLM_BACKEND` | `subscription` |

### 2.1 Which households may use it

The subscription is the operator's own Claude login. Anthropic's terms do not
let it serve other people: "Anthropic does not permit third-party developers
to ... route requests through Free, Pro, Max, or Ultra plan credentials on
behalf of their users" ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)).
So a surface set to `subscription` uses it only in a
household the operator allowed, `households.allow_subscription`; everywhere
else it uses `api`, the instance's API key (`resolve_backend` in
`llm/backends.py`).

- Household 1, the operator's own, is allowed by migration 0058. No other
  household is, until the operator says so:

  ```console
  library household subscription --household 7 --allow   # or --deny
  ```

- A household without it, on an instance with no API key, gets Ask's `503`
  (api.md §1.11). It never falls back to the subscription.
- A household's members read which backend answers them and whether their
  household may use the subscription (`GET /api/settings/llm-backends`); the
  operator's Admin → LLM backend shows the instance's setting (api.md
  §1.10.8).

There were two until 2026-08-31: `series_insight` (`LIBRARY_SERIES_INSIGHT_LLM_BACKEND`,
defaulting to `api`) generated the one-line description shown above a legacy
series chart, and it went with the rest of the series stack. **The mechanism did
not go with it.** `BACKEND_SURFACES` in `src/library/llm/backends.py` is still a
map, the settings view still iterates it, and a second row is still the whole
cost of making another surface switchable — the table is one row long because
only one surface qualifies today, not because the layer collapsed into a
single-purpose switch.

Whichever backend answers, the call is metered the same way and counts
against the household's monthly cap (§9).

That value is a **default**, not the control. The operator changes the
instance's live value in **Admin → LLM backend** (§4.1), which takes effect on
the next request without a restart, and §2.1 still decides per household.
Nothing may read `settings.ask_llm_backend` to decide a live request — call
`library.llm.backends.resolve_backend` instead.

The other nine LLM call sites — extraction, the extraction judge, extraction
repair, markdown generation, email labelling, facet labelling, matter
classification, the amount backfill and chart-rule drafting — all use
`client.messages.parse(output_format=...)`, which validates the response against
a Pydantic schema server-side. **The Agent SDK has no equivalent.** Porting them
would mean asking for JSON in the prompt and parsing it hopefully, discarding
the schema enforcement the extraction pipeline's correctness rests on. Two of
them also send page images as content blocks, which the SDK's prompt surface
cannot take without writing files to disk and re-enabling the built-in file
tools this integration deliberately blocks.

## 3. The harness tax, and how the tool lockdown removes it

The CLI puts a description of every tool it offers into the context of every
call. Left at its defaults it offers a lot: its own built-ins and, because the
credentials are a claude.ai login, **every connector on that claude.ai account**
(Gmail, Slack, Drive, Calendar and so on). `build_options` therefore offers
nothing but library's own tools (§7). With that lockdown the CLI adds almost
nothing to a call.

### 3.1 Measured

A prompt of literally `"Reply with exactly: OK"`, run on the production
container on 2026-11-07 (CLI 2.1.237, SDK 0.2.142):

| Model | Before the lockdown | With the lockdown |
| --- | --- | --- |
| `claude-opus-4-8` | **102,494 tok** | 271 tok |
| `claude-sonnet-4-6` | not measured | 211 tok |
| `claude-haiku-4-5` | **125,580 tok** | 240 tok |

"Before" offered 23 built-ins outside the old blocklist plus about 130 tools
from the account's connectors. The figure grows with whatever the account has
connected: the same measurement read 43,320 on Opus in August 2026, before
more connectors were added. A custom string `system_prompt` replaces Claude
Code's own prompt, so with no tools offered the call is close to the bare
prompt.

### 3.1.1 What it cost on a real turn

The tax was paid per *API call*, and one `tool_loop` makes several. A six-turn
Ask conversation on 2026-11-07, before the lockdown, made 12 model calls and
sent 1.93M input tokens, of which about 1.2M was tool descriptions. The
remaining cost of a turn is library's own system prompt and tool schemas
(about 4k tokens), the conversation history (§7) and the tool results.

### 3.2 What follows from it

- **The lockdown is a security control first.** Ask runs with
  `bypassPermissions`, so any tool the CLI offers can be called without a
  prompt. Ingested email is text a stranger can write, and an Ask turn reads
  it. If the account's connectors were offered, a document could steer the agent
  into sending mail or sharing a file from the owner's accounts. An audit of
  every stored subscription turn up to 2026-11-07 found no call to a tool
  outside library's own.
- **`ask` on the subscription now costs about what it would on the API**, in
  tokens. The subscription's own rolling window is still shared with everything
  else on those credentials.
- **A per-document job still should not be switchable.** `series_insight`, the
  second switchable surface until it was deleted, defaulted to `api`. A
  high-frequency job on the subscription draws on the same window as `ask`, so
  an ingest burst could starve the interactive surface, and §2 explains why the
  structured-output call sites cannot move at all. **A high-frequency,
  small-prompt call site should not be made switchable.**

### 3.3 Cost accounting under a subscription

`cost_usd` keeps being computed from `MODEL_PRICING_USD_PER_MTOK` on both
backends. Under a subscription no such dollars are billed, so the number means
*"what this would have cost on the API"*, and the Ask page labels it
"API-equivalent". The real resource being spent is quota.

Both backends price the same way, by the API's rate card for each kind of input
token:

| Input tokens | Weight |
| --- | --- |
| Fresh | 1x |
| Cache read | 0.1x |
| Cache write, 5-minute cache | 1.25x |
| Cache write, 1-hour cache | 2x |

The CLI writes the 1-hour cache; the API backend writes the 5-minute one. The
SDK's usage reports the split (`cache_creation.ephemeral_1h_input_tokens`), and
`Usage.cache_write_1h_tokens` carries it. Until 2026-11-07 the subscription
path priced every input token at the full rate. Turns from before then record
that higher figure and are not re-priced, because their split was never stored.

## 4. Provisioning

`ask` ships defaulting to `subscription`, so a deploy needs these credentials
in place for the households allowed the subscription (§2.1; household 1) to
answer questions. Every other household's Ask needs `LIBRARY_ANTHROPIC_API_KEY`.
The app still *starts* without them — see §6 for why that is deliberate — but
Ask fails until they exist, and Admin → LLM backend refuses to switch a
surface onto a backend that cannot authenticate.

1. **Authenticate on the host** — on the LXC, not your laptop:

   ```bash
   claude auth login --claudeai
   ```

   It prints a URL; open it anywhere, sign in, and paste the code back. This
   works fine over SSH — it needs a TTY (`ssh -t`), not a local browser — and
   writes `.credentials.json` into the config directory. Confirm with
   `claude auth status`, which should report `loggedIn: true`.

   **Do not use `claude setup-token` for this.** It does something different:
   it mints a long-lived token and *prints* it for use as
   `CLAUDE_CODE_OAUTH_TOKEN`, writes no credentials file, and does not log the
   CLI in — `claude auth status` still says `loggedIn: false` afterwards.
   Library reads the credentials file, so `setup-token` alone leaves the
   subscription backend unusable. (An earlier version of this document
   recommended it, on the strength of a note about a much older CLI. That was
   wrong; it was corrected after the command was run on this host and left
   nothing behind.)

   > On macOS the CLI stores credentials in the Keychain instead of that file,
   > so a Mac host has nothing to mount. This path is for the Linux deploy host.
   >
   > Library sets `CLAUDE_CONFIG_DIR` for the CLI subprocess **only when
   > `.credentials.json` actually exists** in the configured directory. That
   > variable is an override, not a hint: setting it makes the CLI look only
   > there, so naming an empty directory turns working auth into "Not logged in
   > · Please run /login". Setting it unconditionally broke local development
   > against the Keychain, which is why the check exists.

2. **Check the mount is writable by the container user, and owner-only.** The
   compose file mounts `${CLAUDE_CONFIG_DIR:-~/.claude}` at `/app/.claude`
   **read-write** on both `api` and `worker`. Write access is required — see §5.
   The image runs as the unprivileged `app` user (uid 999), so the host
   directory must be owned by it:

   ```bash
   install -d -m 700 -o 999 -g 999 /srv/apps/library/claude
   CLAUDE_CONFIG_DIR=/srv/apps/library/claude claude auth login --claudeai
   chown 999:999 /srv/apps/library/claude/.credentials.json
   ```

   The `chown` is not optional: the CLI writes as the invoking user (root),
   and the container cannot read — let alone refresh — a root-owned file.

   Mode `700` on the directory, not just the file: the file holds a live access
   token *and* a refresh token, and the refresh token is the one that cannot be
   rotated away without a human. Library writes the file itself with `0600` and
   preserves that across every refresh (§5); the directory is yours to get
   right.

3. **Nothing else is needed to *enable* it** — `ask` ships defaulting to
   `subscription`. To change a surface later, use Admin → LLM backend (§4.1)
   rather than editing `.env`; a stored override wins over the environment.

4. **Verify** — `/healthz` reports credential status whenever a surface uses
   OAuth:

   ```bash
   curl -s http://localhost:8000/healthz | jq '{status, claude_credentials, claude_credentials_detail}'
   ```

   `claude_credentials: "healthy"` means the next call will authenticate. Then
   ask a real question, because health checks the credentials, not the path.

### 4.1 Changing a backend later (Admin → LLM backend)

The live value is an instance setting only the operator edits, stored in
`instance_settings` and resolved per request — so a change applies to the next
question with no restart and no redeploy. A household not allowed the
subscription (§2.1) answers on `api` whatever it says.

**Admin → LLM backend** shows, for each switchable surface, the backend in
force, whether it overrides the deployed default, and what that default is. It
also shows whether an API key is configured and the subscription credential
status, so you can tell *before* switching whether the target backend would
work. The tab is in the Admin view and reads `GET /api/admin/llm-backends`,
the instance's setting, which only the operator may read or change. A
household's members read which backend answers *them* (the Ask composer shows
it), without the credential status or the instance's setting.

- Changing a surface: pick a backend from its dropdown. If the chosen backend
  cannot authenticate the API returns `409` and the tab shows the reason (e.g.
  run `claude auth login` on the host), leaving the stored value untouched.
- **Reset to deployed default** deletes the override row, so the surface follows
  `LIBRARY_*_LLM_BACKEND` again.

The environment variables remain the *defaults* — what a surface uses when no
override is stored, which is every deployment until the operator changes something.
Editing `.env` does not override a stored value; clear the override instead.

## 5. Token refresh, and the failure that needs a human

OAuth access tokens expire roughly every 8 hours, and the CLI does not refresh
them itself in a headless container. `library.llm.oauth` refreshes before each
call: it reads `expiresAt`, and within a five-minute buffer exchanges the
refresh token at `POST /v1/oauth/token`.

The webserver also runs that same check on a timer
(`LIBRARY_CLAUDE_CREDENTIALS_CHECK_INTERVAL_S`, default 900 s; `0` turns it off),
whether or not anyone asks a question. Before the timer existed, a refresh
token that died while Ask sat unused stayed invisible: health reads "expired
access token + refresh token present" as healthy until something spends the
token, and on 2026-10-22 that something was the user's own question, after 11
idle days. On the timer, a rejection surfaces within one access-token lifetime,
and the token stays in use.

Three properties matter operationally:

- **Refresh tokens are single-use.** The replacement must be persisted or the
  credentials die. Refreshes are serialised behind a lock and written
  atomically, and this is why the mount cannot be `:ro`.
- **The write is owner-only (`0600`), explicitly.** The atomic rename makes the
  *new* file's mode win, so writing it with default permissions would relax the
  credentials file on every refresh — roughly 8-hourly — undoing the `0600` the
  Claude CLI sets when it first writes them.
- **Refresh is best-effort.** Any failure is logged and swallowed so the call
  still proceeds and surfaces its own auth error, rather than refresh becoming a
  second way for ask to fail.
- **A rejected refresh token is not self-healing.** `400 invalid_grant` means it
  has been revoked and no amount of retrying will help.

### 5.1 Runbook: log in again

Symptoms: the Pushover alert "Library Ask: Claude login needs renewing" or
"Library Ask: questions failing on Claude login" (§5.3); `/healthz` reports
`claude_credentials: "unhealthy"`, for example with the detail
`refresh token rejected by Anthropic (invalid_grant)`; Ask answers 503.

Recovery, on the deploy host, not your laptop. The CLI login is interactive, so
SSH needs a TTY:

```bash
ssh -t root@<deploy host>
CLAUDE_CONFIG_DIR=<mounted dir> claude auth login --claudeai
chown 999:999 <mounted dir>/.credentials.json
```

`<mounted dir>` is the host side of the `/app/.claude` bind mount
(`/srv/apps/library/claude` on the current deploy). **Not `/app/.claude`:** that path
exists only inside the container. Set `LIBRARY_CLAUDE_HOST_CONFIG_DIR` to the host
path and the alert, `/healthz` and the 503 all print these commands with it filled in.
The repo's compose file passes it from the same `CLAUDE_CONFIG_DIR` variable it
mounts. The login prints a URL:
open it anywhere, sign in, and paste the code back. Confirm with
`curl -s http://localhost:8010/healthz | jq .claude_credentials` on the host,
which should read `"healthy"`; the gauge follows within one scrape and the
alert resolves.

No restart needed — the next call re-reads the file.

Health keys the rejection on a hash of the token itself, so re-authenticating
clears the alarm immediately rather than at the next refresh cycle.

Transient failures (5xx, network) are deliberately *not* flagged — they recover
on the next call, and flagging them would train you to ignore the signal.

### 5.2 What a credential failure looks like

`POST /api/ask` answers **503** with the reason and the fix, e.g.:

```
Ask is unavailable: the Claude subscription backend could not authenticate:
refresh token rejected by Anthropic (invalid_grant) — log in on the host:
`CLAUDE_CONFIG_DIR=/srv/apps/library/claude claude auth login --claudeai`, then
`chown 999:999 /srv/apps/library/claude/.credentials.json`
(see docs/llm-backends.md §5.1). Original error: …
```

The commands name the **host** directory, from `LIBRARY_CLAUDE_HOST_CONFIG_DIR`
(§5.1). Without that setting they say `<host dir>` and name the mount instead,
because the container cannot see the host side of its own bind mount. They never
print `/app/.claude` as a host path. Until 2026-10-27 they did (#195): pasted on
the host, `CLAUDE_CONFIG_DIR=/app/.claude claude auth login` created a new
directory library never reads. The bare `claude auth login` that `/healthz` used to
suggest logged in the operator's own `~/.claude` instead. Every non-healthy
`/healthz` detail now ends with the same commands.

Three things this deliberately avoids:

- **A bare 500.** The SDK raises its own error *mid-iteration*, before any
  result message is seen, so an untranslated exception escaped to FastAPI as
  "Internal Server Error" with the reason only in the container log.
- **The SDK's own advice.** It says "Please run /login", but `/login` is an
  interactive slash command inside the CLI — not how a container
  authenticates, and following it does nothing for this deployment.
- **Blaming auth for everything.** When credentials are healthy the message
  reports the underlying failure without a login command, so a CLI crash or a
  rate limit does not send anyone through a pointless re-authentication.

A background job has no user-facing surface to answer with; the same message
reaches the worker log instead. No background job is switchable today — `ask` is
the only surface in `BACKEND_SURFACES` — so in practice this path is reached
only by a job sharing the credentials for another reason.

### 5.3 Monitoring: the gauge and the alerts

The webserver's `/metrics` exposes `library_claude_credentials_healthy`: `1`
while credentials are `healthy`, `0` when a human must act (`unhealthy` or
`degraded`), and no series where OAuth is not in use. It reads the same check
as `/healthz` (`app.claude_credential_status`), evaluated on each scrape, so
the two cannot disagree.

Two Grafana rules page through Pushover. Both messages carry the §5.1 commands
and a link to it.

| Rule | Condition | Catches |
| --- | --- | --- |
| Library Ask: Claude login needs renewing | gauge `< 1` for 5 min; a missing series also fires | a dead or missing login, found by the timer before anyone asks; the webserver not being scraped |
| Library Ask: questions failing on Claude login | any `library_ask_errors_total{kind="subscription_auth"}` increase in 15 min | a question that already failed on auth, even if the gauge still reads `1` |

The rules live in Grafana's database, not this repo. Their definitions are
recorded in the home-server repo's `documentation/grafana-alerting.md`.

## 6. Where the guard lives

An earlier version validated credentials at startup. That check could not
survive a runtime-editable setting: the backend can become `subscription` long
after boot, so a startup check both misses the real case *and* would refuse to
start a container whose credentials are provisioned a moment later — during the
§5.1 recovery, exactly when starting matters most.

The guard therefore lives in two places that still work:

- **Write time.** `set_backend` refuses a backend that cannot authenticate, so
  the API returns `409` and the UI shows the reason. The operator making the
  change hears about it, instead of the next person to ask a question.
- **`/healthz`.** Reports `claude_credentials` whenever a surface uses OAuth, so
  a refresh token revoked *after* the switch was flipped is still visible.

`ask` also drops its "no Anthropic API key" 503 when the household's resolved
backend is `subscription`: an allowed household's Ask needs no API key at all,
titles included. Every other household resolves to `api` and gets the 503
without a key (§2.1).

## 7. Implementation notes

- `src/library/llm/oauth.py` — refresh and health. Ported from
  `homelab-sre/sre-agent`, which learned each edge case from an outage.
- `src/library/llm/subscription.py` — the SDK adapter: `text_call` and
  `tool_loop`.
- **`ANTHROPIC_API_KEY` is blanked in the CLI subprocess environment.** The CLI
  ranks that variable *above* the credentials file and sends it as `X-Api-Key`.
  Library sets it for the API backend, so leaving it visible makes the CLI send
  an API-key header carrying an OAuth token and fail. It is set in exactly one
  place, `build_options`, because a rebuild that dropped it caused a production
  outage in the project this was ported from.
- **`ANTHROPIC_BASE_URL` and `ANTHROPIC_API_URL` are blanked there too.** The
  CLI reads them, and the SDK merges `env` over the container's environment, so
  a base URL set on the container would send subscription calls to wherever it
  points (the LLM gateway, say). The subscription always talks to Anthropic.
  The API-key client has its own setting, `LIBRARY_ANTHROPIC_BASE_URL` (§9.8),
  which the CLI never reads.
- **The CLI offers library's tools and nothing else.** `tools=[]` turns off
  every built-in by allowlist, so a built-in added by a later CLI release stays
  off. `strict_mcp_config=True` limits MCP servers to the one library passes in,
  which keeps out the claude.ai account's connectors. `setting_sources=[]` was
  never enough for that. `skills=[]` turns off skills. The old blocklist
  (`_BLOCKED_BUILTINS`) stays as a second layer. `setting_sources=[]` stops the
  host's `CLAUDE.md` and settings leaking into library's prompts.
  `tests/test_llm_subscription_cli.py` starts the real bundled CLI with no
  credentials and a dead API address. It asserts that the tool list in the
  CLI's startup message is exactly library's, so a CLI upgrade that adds a tool
  fails CI.
- **Turn transcripts stay in Anthropic block form on both backends.** `ask`'s
  preview-then-confirm write gate re-reads stored `tool_use` blocks to decide
  what a later turn may edit, so the SDK path reconstructs the same vocabulary
  from its message stream. A thread stays readable, and the gate keeps working,
  after the knob is flipped either way.
- **History is stuffed, not replayed.** `query()` is stateless and its streaming
  input accepts user turns only, so prior turns are rendered into a
  `<conversation_history>` preamble rather than sent as real message turns. This
  is a genuine behavioural difference from the API backend. Images from earlier
  turns are dropped from that preamble, deliberately — re-sending every
  historical attachment would grow the prompt without bound.

## 8. Licensing

Anthropic's consumer subscription terms cover use through the Claude apps and
Claude Code, and they do not let a subscription serve other people's requests.
That is why the subscription reaches only the households the operator allowed
(§2.1), household 1 by default, and every other household runs on an API key
under the Commercial Terms. It is a reason to keep the batch pipeline on
metered API billing quite apart from the technical ones in §2 and §3.

## 9. The spend ledger and household caps

Every model call, on either backend, goes through one wrapper,
`src/library/llm/metering.py`. Nothing else constructs an Anthropic client,
calls `metering.new_anthropic_client`, reaches past a metered client to its
bare one (`client.inner.messages`) or calls the Agent SDK's `query()`;
`tests/test_every_llm_call_site_metered.py` reads every module under `src/`
and `scripts/` and fails on any of those.

### 9.1 The ledger

`llm_spend` holds one row per call:

- the household, the user (when a person asked), the document (when there is
  one), the **surface** (below), the model and the backend;
- the input, output, cache-read and cache-write token counts;
- `reserved_usd`, the estimate held while the call runs, and `cost_usd`, what
  the call cost once it answered;
- `status`: `reserved`, `settled` or `released`;
- `estimated`: true when `cost_usd` is the reservation's estimate rather than
  an answer's usage (the sweep charged it, or the answer carried no usage;
  §9.2);
- `backfilled`: true only for the rows migration 0057 copied from the older
  records (§9.6).

A row holds no content: no prompt, question, answer, title or filename.
`household_id` has no foreign key, so when a household is erased its rows stay,
with the household's id (`SURVIVES_ERASURE` in `households/erase.py`). The
user and the document are `ON DELETE SET NULL`. Row-level security binds it as
it binds every household table; the `eval` rows (no household) are written on
the system role.

The surfaces:

| Surface | What calls the model |
| --- | --- |
| `extraction` | metadata extraction, and its escalation |
| `extraction_repair` | the fill-only repair pass over the markdown layer |
| `markdown` | page-image markdown generation |
| `facet_label` | the facet labeller |
| `matter_classifier` | filing a document into matters |
| `email_label` | labelling an email's attachments and deciding file or hold |
| `chart_draft` | drafting a chart rule from a question |
| `amount_backfill` | `library backfill-amounts` |
| `ask` | the Ask tool loop |
| `ask_title` | naming a new Ask conversation, and `scripts/backfill_ask_titles.py` |
| `eval` | the extraction judge (`library eval-extractions`), `eval-disclosure`, `eval-recall` and `scripts/record_golden_extractions.py`; no household |

### 9.2 One call: reserve, call, settle

1. **Reserve.** In one transaction holding
   `pg_advisory_xact_lock(LEDGER_KEY, household)`, the wrapper adds the
   household's month-to-date spend (settled `cost_usd` plus open
   `reserved_usd`) to an estimate for this call. Over the cap, it raises
   `HouseholdBudgetExhausted` and **the model is never called**. Otherwise it
   writes a `reserved` row and commits, so every other worker sees the
   reservation before the call starts. The estimate is the model's price for
   `max_tokens` of output plus the request's text at four characters a token,
   1,600 tokens for each image and 3,000 for each page of a PDF (5,000 when
   its pages cannot be counted). A subscription run takes no `max_tokens`: it
   is estimated at 4,096 output tokens and its whole input for each of its
   `max_turns` turns.
2. **Call.** The request goes out.
3. **Settle.** The cost comes from the response's `usage`, priced from
   `MODEL_PRICING_USD_PER_MTOK` with the same cache weights as §3.3. The
   wrapper reads `usage` from the HTTP response itself, before the SDK parses
   the body, so a call that was billed and whose output then failed to parse
   (`messages.parse` raising a validation error) still records its cost.
4. **Release.** A call that gets no answer (a network error, an error status)
   marks its row `released` and costs nothing.

An answer that carries no `usage` is charged its estimate (`estimated`), and
the wrapper logs a warning naming the surface and the row, never the content.
A subscription run that breaks before its result message (which carries the
run's total) is settled from the usage of the turns it already answered, each
API message counted once; from its estimate when those carry none; and
released only when it answered nothing.

The ledger is written in short sessions of its own, never the caller's, so its
commits never commit the caller's work. Each write is shielded from
cancellation: an Ask request whose client went away, or a worker shutting down
and cancelling its task (more than once), still leaves the row settled or
released, and the cancellation then goes on.

A subscription call (§1) is reserved and settled the same way, for the
API-equivalent cost of its tokens (§3.3), with `backend` set to
`subscription`. Caps apply to it exactly as to the API.

How long a call can take, and so how long a reservation lives:

| | Bound |
| --- | --- |
| An API call | 600 s per attempt (`API_TIMEOUT_S`), 2 retries (`API_MAX_RETRIES`), set on the client; 31 minutes with the back-off |
| A subscription run | stopped after 20 minutes (`AGENT_RUN_TIMEOUT`), every turn included; the run then fails as Ask's other subscription errors do (`503`) |
| A reservation (`RESERVATION_TTL`) | the longer of the two, plus 5 minutes: 36 minutes |

A reservation still `reserved` after that belongs to a call that died with its
worker, or whose settle could not be written. The periodic task
`sweep_llm_reservations` (docs/jobs-and-notifications.md §1.2.3) settles it at
its estimate, marked `estimated`: the call may well have been billed, so it
keeps counting against the cap and the daily budgets rather than costing
nothing. A call that does answer after that settles its row at its real cost.
`tests/test_llm_metering.py` ties the TTL to the timeout and retries, so they
cannot drift apart.

### 9.3 The monthly cap, and a daily cap

Each household has a cap per calendar month, from midnight in Amsterdam on the
1st (`metering.SPEND_TIME_ZONE`): `households.monthly_ai_cap_usd`
when the operator set one, else `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD`
(docs/deployment.md). The operator's household, household 1, starts with a cap
of $50 of its own (migration 0060), because it already had a month of spend
when caps arrived; every other household starts on the setting. Setting a
household's cap very high turns it off for that household. One household reaching its cap stops only that household's
calls; the others carry on.

A household may also have a **daily cap**, `households.daily_ai_cap_usd`,
counted from midnight in Amsterdam (the same day as §9.4's budgets,
`llm_spend_day_start`). It is null, meaning none, for every household but the
public demo's, which `library demo setup` gives $2.00 a day
([admin.md §1.1.8](admin.md)); no route or setting changes it. Each
reservation checks the month first and then the day, under the same lock, so
a household over both is told the longer wait. Over the daily cap everything
below happens as for the month: background stages skip with
`"period": "day"` added to the skip detail, and Ask and chart drafting answer
the same `429`, whose `detail` names today instead:
`This household has used its AI budget for today ($1.97 of $2.00). It starts
again at midnight, Amsterdam time; the operator can raise it.`

Over the cap:

- **Background work skips the call** and records why. Extraction, its repair
  pass and markdown record `extraction_skipped`, `extraction_repair_skipped`
  and `markdown_skipped`, and facet labelling and matter classification
  `facet_labelling_skipped` and `matter_classification_skipped`, each with
  `{"reason": "household_budget", "spent_usd": …, "cap_usd": …}`; the email
  labeller keeps every attachment and files the email, as for its daily
  budget. The document still reaches `indexed`.
- **An escalation refused by the cap keeps the first result.** When
  extraction's first call answered with low confidence and the escalation is
  refused, the first call's metadata is applied, the document is set to
  `needs_review`, `extraction_completed` carries `escalation_refused`, and an
  `extraction_escalation_skipped` event records the refusal. Only when the
  first call left nothing usable (its output did not parse) is the extraction
  skipped; that call's cost stays in the ledger.
- **Markdown refused part-way re-pays.** A document whose pages go to the
  model in several batches and is refused after the first keeps those
  batches' cost in the ledger but writes no pages (a partial markdown layer
  would be stamped as done); a later run generates every page again.
- **The daily backfill** (when `LIBRARY_BUDGET_BACKFILL_ENABLED` is on)
  re-queues the extraction and markdown skips, and the matter classification
  skips (`classify_document_matters`), once the household is under its cap
  again. Facet labelling and the repair pass are not re-queued: neither has a
  job of its own, and re-running them would re-pay the extraction or markdown
  they follow. `library label-archive --household N` labels every document
  that has no labels.
- **The operator's backfill commands** (`library backfill-amounts`, `library
  label-archive`) stop calling for a household at its first refusal, and
  print one line with the cap, the month's spend and the date it resets.
  `backfill-amounts` runs across households and bills each document to its
  own.
- **Ask and chart drafting answer `429`** with the body below, when the cap
  refuses their first call. A title call refused after the answer keeps the
  placeholder title, and the log line names the cap.
- **An Ask turn the cap stops part-way stands.** Its first call has read the
  archive and been paid for, so when the cap refuses a later call of the tool
  loop, the turn ends there with an answer that opens `I had to stop before I
  could finish this answer.` and goes on with the cap's message. It is saved
  with the cost of the calls it made, it cites nothing, and no title call
  follows it. A turn on the subscription is reserved as one call before it
  starts, so the cap stops it only before it begins.

  The body:

  ```json
  {
    "detail": "This household has used its AI budget for this month ($5.02 of $5.00). It starts again on the 1st; the operator can raise it.",
    "code": "household_ai_budget_exhausted"
  }
  ```

A second `429` is separate from the cap: `POST /api/ask` and `POST
/api/spending/draft` also count requests per person and per household
(`LIBRARY_AI_REQUESTS_PER_USER_PER_HOUR`, default 60, and
`LIBRARY_AI_REQUESTS_PER_HOUSEHOLD_PER_HOUR`, default 150;
`auth/usage_limits.py`, docs/api.md §1.2.1). Over either, the request is
refused with `Retry-After` before any model call, and nothing is reserved.

### 9.4 The instance's daily budgets

`LIBRARY_EXTRACTION_DAILY_BUDGET_USD`, `LIBRARY_MARKDOWN_DAILY_BUDGET_USD`,
`LIBRARY_EMAIL_LABEL_DAILY_BUDGET_USD` and
`LIBRARY_MATTER_CLASSIFICATION_DAILY_BUDGET_USD` stay as the operator's circuit
breaker across every household. They now read the ledger: today's spend, from
midnight in Amsterdam (migration 0092; the clock changes give 23- and 25-hour
days), on their surfaces, settled plus reserved, in every household, through the
function `llm_spend_today(surfaces)` (`SECURITY DEFINER`, owned by
`library_system`, callable by `library_app`), so a household's session can read
the instance's total without seeing any household's rows. A budget skip still
records `{"reason": "budget"}`.

### 9.5 Reading it

- `GET /api/household/ai-usage` (a member or above): the household's month to
  date, settled and reserved, its cap, and the spend by surface
  (docs/api.md §1.26.6).
- `GET /api/admin/ai-usage` (the operator): every household's month, erased
  households included, and the `eval` spend.
- `PATCH /api/admin/households/{household_id}/ai-cap` (the operator): set a
  household's cap, or `null` for the default.

### 9.6 The rows from before the ledger

Migration 0057 copies the current month's spend from where it was recorded
before: the `cost_usd` of the completion events in `ingestion_events`, the
label usage in `held_emails.trace` and `ask_turns.cost_usd` (an Ask turn's
row carries its title call too). Each becomes a `settled` row with
`backfilled = true`. A cost of 0, and spend from earlier months, are not
copied.

### 9.7 Who a call is for: `metadata.user_id`

Every API-key call carries the Messages API's own `metadata.user_id`, so the
home server's LLM gateway can count usage per person. The value is opaque:
a user's database id as a string, never a name or an email address
(Anthropic asks for no personal information in that field). The wrapper adds
it from the meter's `llm_user` (`llm_user_id` in `llm/metering.py`):

| Call | `metadata.user_id` |
| --- | --- |
| Ask, its thread title, and drafting a chart rule | the asking user's id |
| The same, by a public-demo account | `demo` |
| A document's extraction, repair, markdown and matter filing | its uploader's id; none for a document nobody uploaded (mail-in) |
| Facet labelling, email labelling, `backfill-amounts`, the `eval` commands | none: no person is behind them |

The meter's `llm_user` is separate from the ledger's `user_id`, which stays
"the person who asked" (§9.1): a document's stages are not written to the
ledger as its uploader's. The subscription backend runs the Claude Code CLI
and does not go through the gateway, so it sends nothing.

### 9.8 Sending API-key calls through the LLM gateway

`LIBRARY_ANTHROPIC_BASE_URL` sends every API-key call to an
Anthropic-compatible gateway instead of Anthropic: the home server's LLM
gateway, which counts usage per app and per person (§9.7) and picks which
Anthropic key pays. Set it to the gateway's URL and put the app's gateway token
in `LIBRARY_ANTHROPIC_API_KEY`; the SDK sends that as `x-api-key`, as it would a
real key. Unset or empty, calls go to Anthropic's own API, as before.

It is library's own setting rather than the SDK's `ANTHROPIC_BASE_URL` because
the Claude Code CLI behind the subscription backend reads that variable too.
The subscription never goes through the gateway: `build_options` blanks
`ANTHROPIC_BASE_URL` and `ANTHROPIC_API_URL` in the CLI's environment (§7), so
even a container-wide value cannot reroute it.

`new_anthropic_client` in `llm/metering.py` is the only place an Anthropic
client is built, and `metered_client` passes it the setting, so every API-key
surface (extraction, repair, markdown, matter filing, facet and email
labelling, Ask on the `api` backend, chart drafting, the `eval` commands)
follows it. Metering and the household caps (§9.1 to §9.4) are unchanged: the
ledger still prices each call from the `usage` in its answer, which the gateway
passes through.
