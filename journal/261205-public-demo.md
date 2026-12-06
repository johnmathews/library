# The public demo: throwaway accounts in one locked-down household

Issue #252 asked for a public demo the showcase can link to: an archive of
made-up documents behind one click, safe for any stranger, clean the next day.
This run built it in one worktree and one branch. It ships switched off; putting
it live is a separate step that waits for the owner. The decision record is
[ADR 0003](../docs/adr/0003-public-demo-throwaway-accounts.md), and the
operator's page is [admin.md §1.1.8](../docs/admin.md).

## The owner's choices

Asked at the start (2026-12-05, about 21:00 CET):

- sign-in: **a throwaway account per visit**, so visitors never see each
  other's Ask threads, saved views or preferences;
- Ask: **on, with a small daily cap**, set at the plan gate to **$2 a day**;
- reset: **nightly**.

At the mockup gate the owner picked the design system's information Banner as
the first line of each page's content (Ask's full-height layout leaves it out)
and a secondary "Try the demo" button under Sign in.

## What was built

- **Demo accounts and the lockdown (W1).** Migration 0093 adds `users.is_demo`,
  `households.is_demo` (a partial unique index allows one demo household) and
  `households.daily_ai_cap_usd`. `route_policy.DEMO_DENIED` lists the nine
  `/api` routes and the MCP mount a demo account is refused; the gate answers
  them `403` before the access check, and every other route a viewer reaches
  is in `DEMO_ALLOWED`, with a test that fails on a route in neither. The MCP
  server refuses a demo account's token on every call too, the demo household
  never gets a mail-in token, and a demo member gets no recipient.
- **The demo login (W2).** `GET` and `POST /api/auth/demo`: the `POST` makes
  `demo-<random>` with no email and no usable password, a viewer of the demo
  household, and signs it in. Ten a client an hour, 300 live accounts at most.
- **A daily AI cap (W3).** Checked in `reserve_in` after the monthly cap,
  under the same lock, on the Amsterdam day. Null for every household but the
  demo's.
- **The made-up archive and its seeder (W4).** 24 Dutch and English household
  documents, two notes and two charts, kept as Python data, rendered to PDF
  with fpdf2 at seed time and filed without a model call. Dates move by whole
  months with the seeding day, so each monthly bill keeps its own calendar
  month. `library demo setup`, `seed`, `reset` and `remove`.
- **The nightly reset (W5).** The `demo_reset` task at 04:07 UTC deletes every
  demo account, waits up to ten minutes for the household's jobs, resets the
  household, removes mail-in tokens and senders, and seeds again.
- **The frontend (W6).** The button, the banner, and demo-aware hiding: no
  Create or Leave household, no password, delete, Notifications or Connected
  apps. For every viewer, not only demo ones, Charts and held emails now hide
  the writes the server would refuse.
- **Ask's body (W7)**, below.

## What was measured

The evaluation suspected that `/api/ask` read a body of any size. On a local
stack, signed in as a demo account, a 110 MB `POST /api/ask` was read in full:
`422` after about two seconds, the api's memory rising by about 200 MiB of its
512 MiB limit, and the `422` echoing the whole body back. Ask now refuses a body
over five of the largest images plus 1 MiB with `413` before reading it (about
5 ms, memory flat), takes images of at most 10 MB of base64 (the Claude API's own
per-image limit, so the images it refused anyway are refused earlier), and drops
`input` from its `422`. With the middleware taken out, the test goes red.

## Surprises

- **There is no `library household erase`.** The plan named it as the way to
  remove the demo. Erasure is a job queued when a household runs out of
  members, so removal became `library demo remove --confirm "Demo library"`:
  it deletes the demo accounts and the owner, then queues the erasure.
- **The one-demo-household index and fixture order.** Any test that makes an
  `is_demo` household must remove it, or the next test's insert hits the unique
  index. `created_households` deletes every household newer than the newest
  one it saw when it started, so a fixture that makes the demo household has
  to request `created_households` itself: run the other way round, the
  baseline already includes the demo household, which then outlives the
  test.
- **Login CSRF on the demo route.** Like login, `POST /api/auth/demo` is
  CSRF-exempt: the visitor has no session yet. A form on another site could
  then swap a signed-in member's session for a demo one. A request the browser
  marks `Sec-Fetch-Site: cross-site` is now refused with `403`.
- **A reset must delete the visitors first.** `reset_household` gives every
  member a recipient back, so a visitor still a member at that point would put
  their account into the shared vocabulary.
- **The operator is not a member of the demo household**, for the same
  reason: their real name would become a recipient every visitor sees. Hence
  the "Demo owner" account that cannot sign in.
- **The banner names no time.** The reset runs on a UTC schedule, which moves
  an hour against Amsterdam at each clock change.

## What remains

- **Production rollout (W9), with the owner's approval:** verify the deploy,
  run `library demo setup` on production, set `LIBRARY_DEMO_ENABLED=true` with
  the Content-Security-Policy enforced and the `/metrics` token in the
  home-server repository's configuration, then try the demo through Access.
  The Access bypass and the showcase tile's link stay the owner's call.
- **#282:** a household reset killed between its commit and its file removal
  leaves stored files behind (found here, older than the demo).
- **#283:** no digest of the ADRs in force, and no gate keeps one.
- **#284:** the Ask composer checks no image size, so a large phone photo fails
  with the server's `422`, as it already failed at the API before.
- **#285:** about 30 client addresses can fill the demo (10 sessions each per
  hour against a ceiling of 300) until the nightly reset. Availability only.

## The wrap-up review (confirmed by tests)

A fresh code review of the whole diff found no way out of the demo household
and two defects, both fixed before the push:

- **A rollback past migration 0093 would lift the lockdown.** An older image
  never reads `users.is_demo`, so a live demo session would become an
  ordinary account that may create a household or mint a token. The
  downgrade now refuses while any demo account exists, and the rollback
  runbook removes the demo first (`test_0093_downgrade_refuses_while_demo_accounts_exist`,
  red before the fix).
- **A refused reset rolled back its second round of deletions**, so visitors
  who arrived during the job wait lived another day while the report counted
  them deleted. They are now deleted again on their own and committed
  (`test_a_visitor_who_arrives_during_the_wait_is_gone_after_a_refused_reset`,
  red before the fix: two visitors left).

A separate documentation audit found eight stale or incomplete statements
(the retry list's task count, monthly-only cap wording in the chart and Ask
docs, the ADR index); all fixed.

## What is deliberately not done

- The demo is not set up on production, and `LIBRARY_DEMO_ENABLED` stays off
  there: the owner chose to deploy the code only and take that step later.
- The daily cap has no admin route; it is set once by `library demo setup`
  and otherwise in SQL, because only the demo uses it.
- No global hourly limit on demo logins (#285 holds the options).
