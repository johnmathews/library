# Open signup and many households

**Status:** accepted (2026-12-02), amended 2026-12-05 (§6: signup may open without terms or a privacy notice). Supersedes the single-household authorization decision archived at [../archive/261202-shared-library-authorization-model.md](../archive/261202-shared-library-authorization-model.md).

This is a point-in-time decision record. It is not kept in step with the code.
Decision ids (D1 to D14) and work-unit ids (W2, W37 and so on) refer to the
improvement plan this record came from; the plan is not part of the repository,
so each decision is restated here in full.

## 1. Context

Library was designed for one household: named family accounts sharing one
library, with no per-user ownership of documents. The request is that anyone
can sign up and get a household of their own. The owner chose, in answer to
four questions:

1. Who may create a household: **anyone** (fully open signup).
2. AI usage of other households: **shared, with a cap per household**.
3. Membership: **several members per household, and a person can belong to
   several households**.
4. Email ingestion: **a plus-address per household**.

The single-household authorization decision said it "would need revisiting only
if the app is ever opened beyond a single trusted household". This record is
that revisit. The existing household keeps all its documents, files and
settings; a second household sees none of the first one's data.

## 2. Decisions

1. **D1: isolation is Postgres row-level security plus explicit app filters.**
   Row-level security (RLS) is the floor, because about 30 raw-SQL sites, three
   views and Core tables sit outside any ORM filter. App filters stay on top,
   and a second CI pass of the isolation suite runs as a `BYPASSRLS` role to
   prove they are complete on their own. Rejected: ORM-only filtering through
   `with_loader_criteria`, which cannot reach the raw-SQL sites.
2. **D2: three database roles.** `library` stays the owner and runs migrations
   (it is the bootstrap superuser and cannot be reassigned). `library_app`, with
   no superuser and no `BYPASSRLS`, runs the api and worker. `library_system`,
   with `BYPASSRLS`, runs periodic cross-household jobs and operator CLI
   commands.
3. **D3: the tenancy key is `household_id`, on 29 tables.** Composite foreign
   keys `(household_id, x_id)` point at `UNIQUE (household_id, id)` on 12
   parents, with `ON DELETE SET NULL (col)` where today's key sets null. ORM
   relationships are pinned with `foreign_keys=` and a household-equality
   `primaryjoin`. Rejected: a schema or database per household, which
   multiplies migrations and connection pools under open signup.
4. **D4: the household context is transaction-local.**
   `set_config('app.household_id', h, true)` runs in an `after_begin` listener
   and, explicitly, inside a transaction already open when the household is
   resolved. Policies read `nullif(current_setting(...), '')::bigint`, so with
   no context a session sees zero rows. After the contract step, inserts stamp
   the household through `DEFAULT app_household_id()`, which covers link tables
   and Core inserts.
5. **D5: the migration runs expand, then code, then contract.** Signup cannot
   open before the contract migration (W37). No existing constraint name is
   reused while the old image may still run, because `ON CONFLICT` targets them
   by name.
6. **D6: storage moves to a per-household root.** The layout is
   `/data/households/<h>/{originals,derived}/<sha shards>`. The first household
   is moved by a resumable CLI command, because the migrate container mounts no
   `/data`. Rejected: reference counting, which keeps the purge hazard one bug
   away and makes erasure harder.
7. **D7: roles.** The operator is today's `users.is_admin`. Each membership
   carries `owner`, `admin`, `member` or `viewer`. `viewer` is read-only and
   serves a planned public demo household.
8. **D8: taxonomy.** Kinds and facets are per household, seeded when the
   household is created. Creating taxonomy by use (PATCH, Ask, MCP) stays
   member-level. Rename, merge and delete are household-admin.
9. **D9: AI.** Every multi-household surface uses an Anthropic API key, never
   the subscription login. The subscription stays an operator-only option. One
   metering wrapper replaces every client construction: it reserves, settles per
   response and releases. Caps are monthly per household. Instance daily
   budgets stay as an operator circuit breaker read from the same ledger.
10. **D10: email.** Each household has a 128-bit plus-address token, rotatable
    with a 7-day grace. Routing reads `Delivered-To`, then `X-Original-To`, then
    To:. Unknown or ambiguous tokens go to a Rejected folder before any LLM call.
    Each household has a default-deny sender allowlist.
11. **D11: accounts.** New accounts sign in by email. Usernames stay for
    existing accounts and are generated, hidden, for new ones. Outbound mail goes
    through a configurable SMTP transport. Abuse controls are ALTCHA proof of
    work plus per-IP, per-domain and global daily caps stored in the database;
    Turnstile is the swap if abuse appears. Passwords are at least 15
    characters, checked against a bundled common list and the HIBP k-anonymity
    range API.
12. **D12: fair scheduling ranks jobs by household backlog at defer time.**
    Each job's priority is minus the household's count of waiting jobs; periodic
    jobs get priority 100. Rejected: per-household queues (no fairness with one
    worker), queueing locks (they reject bulk uploads) and `lock_mode` (absent
    in procrastinate 3.8.1).
13. **D13: switching household reloads the page.** The frontend's setup stores
    hold private closure state that no store reset reaches.
14. **D14: signup ships behind `LIBRARY_SIGNUP_ENABLED`, off by default.** The
    flag is read per request. It turns on only after the isolation ledger is
    empty, the contract migration has shipped and the live probe passes (W39).
    Households can be created by the operator through the CLI well before that.

## 3. Gate decisions (2026-12-02)

1. All three milestones were approved: A (isolation), B (household product) and
   C (open signup).
2. Labels: members create, household admins rename, merge and delete; permanent
   delete is household-admin (D8, W21).
3. The home-network origin moves to HTTPS so Secure cookies work there (W36).
4. Solo session; a second frontend lane is reviewed at the start of Milestone B.

## 4. Non-goals

1. Multi-factor authentication. The 15-character password floor is OWASP's floor
   without MFA. MFA is a later plan.
2. Billing or payments for households. Caps limit cost; they do not charge
   anyone.
3. Languages beyond Dutch and English in extraction and full-text search.
4. Lifting the `mcp` 1.28.1 hold. The documented hold stays; the request body is
   capped instead.
5. Horizontal scaling. The in-process rate limiter stays where a daily window is
   not needed; signup limits move to the database because they must survive
   restarts.
6. A per-household subscription login. The subscription terms forbid it.
7. Shortening the long status stamps in the docs, which is unrelated.

## 5. Consequences

- Until the contract migration ships, the live behaviour is still the archived
  single-household model.
- Reviewers and tooling that assumed "no per-user ownership is intended" must
  stop assuming it once household scoping is live: cross-household access is a
  vulnerability from then on.
- The living docs (`architecture.md`, `api.md`, `admin.md`, `frontend.md`,
  `ingestion.md`, `ask.md`, `mcp.md`, `llm-backends.md`) are rewritten to match
  the shipped behaviour in the final documentation unit, not in advance.

## 6. Amendment (2026-12-05): signup may open without terms or a privacy notice

The owner decided at a planning gate on 2026-12-05, in their words: "we will
skip the privacy notice and the GDPR considerations", and, asked whether that
means signup may open without them, "Open signup without them".

Until then a terms of use and a privacy notice were preconditions for turning
signup on: the api refused to start with the flag on while either page was
missing. From this amendment they are optional:

- With none of `LIBRARY_SIGNUP_TERMS_VERSION`, `LIBRARY_TERMS_PATH` and
  `LIBRARY_PRIVACY_PATH` set, signup asks for no acceptance and an account
  records no terms version.
- With all three set, nothing changes: a signup accepts the current version.
- With some set and not others, the api still refuses to start with signup on,
  and names what is missing. A half-finished setup is far more likely a mistake
  than a choice, and opening signup without the terms the operator meant to
  have is the outcome to avoid.

The other preconditions in D14 and [accounts.md §1.7](../accounts.md) stand:
mail, the ALTCHA secret, the client address behind the proxy, `Secure`
cookies, the enforced Content-Security-Policy and the live isolation probe.
The privacy and data-protection questions the notice would have answered are
deferred by the owner, not resolved; adding the pages later needs only the
three settings.
