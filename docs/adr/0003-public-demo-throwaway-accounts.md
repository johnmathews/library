# A public demo of throwaway accounts in one locked-down household

**Status:** accepted (2026-12-05).

This is a point-in-time decision record. It is not kept in step with the code.
Its decision ids (D1 to D7) and work units refer to the improvement plan of run
`manual-20261205T195450Z`, which is not part of the repository; each decision
is restated here in full. [admin.md §1.1.8](../admin.md) is the living
description of the demo.

## 1. Context

Issue #252 asked for a public demo, so the owner's showcase can link to
Library: an archive of made-up documents that any stranger can open with one
click, use safely and find clean the next day. Until then the public host
showed only the sign-in page.

Library is multi-household (ADR 0001): row-level security keeps each
household's rows apart, and a viewer cannot change a household's documents.
But a viewer could still reach things that are not one household's data:
create a household of their own (uploads, Ask on the operator's API key,
disk), accept an invite, mint an API token or approve an MCP client that
outlives the visit, set a password on the account, store Pushover
credentials that make outbound calls, read the mail-in address that would
deliver mail to every visitor, and spend the operator's money on Ask without
a per-day bound. A stranger with a viewer account had all of that.

The owner answered three questions on 2026-12-05:

1. How visitors sign in: **a throwaway account per visit**.
2. Whether Ask works in the demo: **on, with a small daily cap** ($2 a day).
3. How often it resets: **nightly**.

## 2. Decision

1. **A throwaway account per visit (D1, D4).** "Try the demo" on the sign-in
   page calls `POST /api/auth/demo`, which makes an account named
   `demo-<random>` with display name "Demo visitor", no email, no usable
   password and `users.is_demo` set, adds it to the demo household as a
   viewer and signs it in. With no email and no `signed_up_at` it never meets
   signup, verification or the signup purge, so public signup can be switched
   on later without touching the demo. One client may start ten an hour, and
   at 300 live demo accounts the next visitor is told the demo is full.
2. **The lockdown is at the route gate (D2).** `route_policy.DEMO_DENIED`
   lists the routes a demo account is refused: creating a household,
   accepting an invite, making tokens, approving an OAuth client, changing
   the password, the notification settings, the email-triage and LLM-backend
   settings, the household's mail-in address, and the MCP mount.
   `enforce_route_policy` answers those `403` "Not available in the demo."
   before the access check, and the MCP server refuses a demo account's
   token on every tool call as well. Every other route a viewer can reach is
   in `DEMO_ALLOWED`, and a test fails when a route is in neither, so a new
   route needs a decision. Refusals sit in one place, not in the handlers.
3. **The demo household has an owner that cannot sign in (D3).**
   `library demo setup` makes "Demo owner", an inactive account with no
   email, as the household's only owner. The operator is not a member,
   because every member's name becomes a recipient in the household's
   vocabulary, which every visitor would then see.
4. **The demo runs on the production instance.** It is one household marked
   `households.is_demo` (a partial unique index allows one), with no mail-in
   address and no use of the operator's Claude subscription. Its documents
   are made-up Dutch and English household papers, kept as Python data and
   rendered to PDF at seed time, filed without a model call.
5. **A daily AI cap per household (D5).** `households.daily_ai_cap_usd`,
   null for every other household, is checked after the monthly cap under the
   same lock, against the day from midnight in Amsterdam. The demo's is
   $2.00 (and $62.00 a month). Over it Ask answers the same `429` as for the
   month, naming today.
6. **A nightly reset (D7).** The worker's `demo_reset` task, at 04:07 UTC
   while `LIBRARY_DEMO_ENABLED` is on, deletes every demo account with its
   sessions, tokens, Ask threads and saved views, waits for the household's
   running jobs, resets the household, removes any mail-in token and sender,
   and seeds the archive again. It keeps the household, its owner, its caps
   and the spend ledger.
7. **A cross-site demo login is refused.** A `POST /api/auth/demo` the
   browser marks `Sec-Fetch-Site: cross-site` gets `403`. Like login it is
   CSRF-exempt, because the visitor has no session yet; without the check, a
   form on another site could replace a signed-in member's session with a
   demo one (login CSRF).
8. **Ask's request body is capped.** A test on a local stack sent a 110 MB
   `POST /api/ask` as a demo account: the api read and parsed all of it,
   about 200 MiB of its 512 MiB, and echoed it back in the `422`. Ask now
   refuses a body over five of the largest images plus 1 MiB with `413`
   before reading it, takes images of at most 10 MB of base64 (the Claude
   API's own limit), and leaves what was sent out of its `422`.
9. **Off by default.** `LIBRARY_DEMO_ENABLED` hides the button, answers both
   demo routes `404` and stops the reset. `library demo remove` deletes the
   demo accounts and the owner and queues the household's erasure.

## 3. Options considered

1. **One shared demo login** (a published username and password). Rejected:
   every visitor would see every other visitor's traces, their Ask threads,
   saved views and preferences, and anyone could change the password or the
   account's settings for everyone until the next reset. Per-visit accounts
   cost one row each and are deleted every night.
2. **A sandbox household per visitor.** Each visitor would get an owned
   copy of the archive to change freely. Rejected: an owned household is
   exactly what the lockdown has to prevent (uploads, invites, export), each
   copy is a full seed with its thumbnails and embeddings, and the reset would
   have to erase hundreds of households a night. A read-only household shows
   the product as well.
3. **A separate demo instance.** Rejected for now: a second stack to deploy,
   upgrade and keep in step on the same small host, for isolation that
   row-level security and the lockdown already give. The shared resources it
   would separate (the AI budget, the job queue, disk) are bounded instead by
   the daily cap, the account ceiling and the read-only role.

## 4. Consequences

- Demo visitors share the instance with real households. A defect in
  row-level security or in the route gate would reach real data, so the
  isolation suite and the demo tests guard both, and a new route cannot ship
  without a demo decision.
- Visitors leave no trace for each other. What a viewer can write (Ask
  threads, saved views, display preferences) belongs to their own account,
  and the household's documents, vocabulary and charts are read-only to
  them. Deleting their own account or leaving the household stays allowed:
  it harms no one, and the interface does not offer it.
- The demo household's spend counts in the instance's ledger and daily
  budgets. At most $2.00 a day goes to visitors, whatever their number.
- "Demo owner" appears as a recipient to visitors. It is harmless and keeps
  the operator's name out.
- The daily cap has no route or command; it is changed in SQL
  ([admin.md §1.1.8](../admin.md)).
- A reset that still finds a running job after ten minutes deletes the
  accounts but leaves the content until the next night, and fails visibly.
- Putting the demo live (setting it up on production, the flag, and the
  host's Access bypass) is a separate step that needs the owner's approval;
  the host side lives in the home-server repository.
