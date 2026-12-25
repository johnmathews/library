# Roles, permissions and admin views

**Status:** active. **Last updated:** 2026-12-25 (§1.1.8: the demo reset runs at 08:07 UTC, by day). Before that, 2026-12-23 (wording: "consume folder" is now "inbox folder"). Before that, 2026-12-13 (§1.1.3: the member list gains `POST /api/documents/{document_id}/findings/resolve` and `/findings/reopen`). Before that, 2026-12-12 (the kinds row: `PATCH /api/admin/kinds/{slug}` also sets the hint extraction reads, #307). Before that, 2026-12-11 (a new household's default kinds are sixteen: Tax joined them, migration 0096). Earlier, 2026-12-07 (§1.1.3: the viewer list gains `GET /api/stats/documents-over-time`, a demo-allowed read). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, §1.1.8's reset time read against `jobs.py`, with `tests/test_demo_reset.py` passing. Before that, 2026-12-23 — method: partial, the changed wording read against `inbox.py`; `households/` and the admin routes are unchanged. Before that, 2026-12-13 — method: partial, the §1.1.3 member list read against `auth/route_policy.py` after the two `findings/` routes joined it, with `tests/test_route_policy.py` passing. Before that, 2026-12-12 — method: partial, the kinds row read against `api/admin/taxonomy.py`, with the kind tests in `tests/test_admin_api.py` passing. Before that, 2026-12-11 — method: partial, the default-kinds sentence read against `households/seed.py` `DEFAULT_KINDS`, with `tests/test_household_seed.py` passing. The rest carries its 2026-12-07 verification forward (in this file's history).
**Covers:** src/library/households/quota.py, src/library/api/admin/users.py, src/library/auth/deps.py, src/library/auth/route_policy.py, src/library/households/service.py, src/library/households/invites.py, src/library/households/erase.py, src/library/households/export.py, src/library/demo/setup.py, src/library/demo/reset.py

Library has two kinds of authority, and they do not mix:

- **The operator** runs the instance: the system pages, user accounts, the
  LLM backends and the FX rates every household shares.
- **A household role** (`owner`, `admin`, `member` or `viewer`) says what a
  user may do in one household: its documents, its vocabulary, its
  currencies.

Being the operator gives no household role, and no household role makes
anyone the operator. Everything else is an ordinary signed-in user.

## 1.1 The roles

### 1.1.1 The operator

The operator flag is the column `users.is_admin` (BOOLEAN, default `false`;
migration `0014`). The code and the API call it `is_operator`
(`User.is_operator`, and `is_operator` on `GET /api/auth/me`). The column
keeps its old name: renaming it would touch the CLI's `set-admin`, the user
admin API and the frontend's Users panel at once. `GET /api/auth/me` also
still returns `is_admin`, with the same value, for clients that read it.

An operator reaches a household's data only as a member of it, with that
membership's role. The operator routes need no household: an operator who
belongs to none reaches them, and sees no household's rows there (row-level
security shows a request in no household none). An operator who is in a
household works in it on those routes too, as on every other.

The operator flag is set from the host only; signup never sets it:

```bash
# make an existing user the operator
library user set-admin alice
# revoke
library user set-admin alice --revoke
# or create one directly (they also become an owner of household 1)
library user add alice --admin --household 1
```

`library user add` puts the new user in exactly one household, which it
must be told, and makes their recipient there:

```bash
library user add alice --new-household "Example household"  # a new one; alice owns it
library user add bob --household-of alice                   # alice's only household
library user add carol --household 2 --role viewer          # an existing one, by id
```

Without one of the three it refuses and creates nothing: household 1 is not
where a user lands for want of another (migration 0082's release). On a new
install the instance's first household is `--household 1`.

With `--household-of` or `--household` the role is `--role` (`viewer`,
`member`, `admin` or `owner`), by default `owner` with `--admin` and
`member` without. Whoever founds a household owns it. `--household-of` a user
in several households is refused: pass `--household`. `POST
/api/admin/users` takes `new_household_name` or `household_id`, and with
neither uses the household the operator's request works in; with no such
household it refuses (`422`) ([api.md §1.18](api.md)). The Admin page's
create-user form sends neither, so its new user joins the household the
operator is working in.

Two more commands manage households from the host:

```bash
library household list                                     # id, name, members, owners
library household add-member bob --household 2 --role admin  # or --household-of alice
library household subscription --household 2 --allow  # Ask on your Claude login there; --deny undoes it
library household import-pdf-passwords --household 1  # LIBRARY_PDF_UNLOCK_PASSWORDS into household 1's own list
library household email-token --household 2           # its mail-in address; --rotate for a new one
library household email-token --household 1 --adopt <tag>  # keep the +tag mail went to before households
library household import-email-senders --household 1  # LIBRARY_EMAIL_ALLOWED_SENDERS into household 1's own list
```

`email-token` and the mail-in settings are in [deployment.md
§1.7.7](deployment.md). Run `--adopt` on the server only: the tag is what
picks the household, so keep it out of files, commits and tickets.

These operator commands run on the system role, which must have
`BYPASSRLS`: on any other they stop with the same explanation the api and
the worker give at startup ([deployment.md §1.1.3](deployment.md)), rather
than find no household and do nothing. `LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK`
turns that into a warning.

`library user list` shows each account's flag and active state.

`library user add` and `library user passwd` check the password against the
same policy as the admin API ([api.md §1.9](api.md)). A password that fails
prints a `warning:` with the reason and is saved anyway.

### 1.1.2 Household roles

Each membership (`household_memberships.role`) carries one role, ordered
`viewer` < `member` < `admin` < `owner`; each can do everything the ones
below it can. A request works in one household (the session's chosen one,
the token's, or the user's only one), and its role there is what counts.

- **viewer** reads: documents, files, comments, the vocabulary, spending,
  jobs, held mail. A viewer may also ask Ask questions, keep their own Ask
  conversations and saved views, and preview a spending question without
  saving it. A viewer's Ask has no metadata-edit tool, and their MCP
  connection's write tools refuse (docs/mcp.md §1.4).
- **member** also changes the household's documents (upload, edit, soft
  delete, restore, notes, comments, labels, payments, saved charts, held
  mail) and creates vocabulary: a project, matter, kind, sender, recipient,
  facet or facet value, by naming it on a document or with its create route.
- **admin** also curates the vocabulary (renames, merges and deletes kinds,
  senders, recipients, facet values, projects and matters, and adds facet
  aliases), deletes documents permanently, and lists and renames the
  household's currencies.
- **admin** also manages the household's members and invites: invites
  people, and changes the role of or removes its members and viewers (§1.1.4).
- **owner** can do everything an admin can, and also manages admins and
  other owners, and makes people owners. Only an owner exports the household
  and erases it (§1.1.5).

A user created as the operator (`library user add --admin`, or
`POST /api/admin/users` with `is_admin`) becomes an owner of the existing
household they join; anyone else a member, unless a role is given.
Whoever founds a new household owns it. So
the operator of an existing instance, an owner of household 1, keeps every
capability.

### 1.1.3 Who may call what

`src/library/auth/route_policy.py` holds `ROUTE_POLICY`, one entry per
route of the app, keyed by method and path. One dependency,
`enforce_route_policy` in `auth/deps.py`, attached where the `/api` router
is built, reads it on every `/api` request:

- anonymous → **401** (from `current_user`, first);
- a route the table does not list → **403**, so a new route is closed until
  it gets an entry;
- `public` and `self` routes pass;
- `operator` routes need the operator flag;
- `viewer`, `member`, `household_admin` and `household_owner` routes need
  that household role (`viewer`, `member`, `admin`, `owner`) or higher in the
  household the request works in. With no household to work
  in, the no-household `403` or `409` of [api.md §1.9.5](api.md) comes first.

`require_operator` and `require_household_role(minimum)` are the two checks
it uses, and either can be used as a dependency on its own. The refusals
name the request, the role it needs and who can do it ([api.md §1.9.6](api.md)).

The table, by what each route needs (`self`: any signed-in user, in no
household; `MOUNT /mcp`: the MCP server, whose write tools also need a
member). `tests/test_route_policy.py` checks this list against the table,
and calls every route as each role to check the table is what the app
enforces:

<!-- route-policy:start -->
- **public** (20): `GET /healthz`, `GET /metrics`, `GET /.well-known/oauth-protected-resource/mcp`, `GET /.well-known/oauth-protected-resource`, `GET /.well-known/oauth-authorization-server/mcp`, `GET /.well-known/oauth-authorization-server`, `GET /.well-known/openid-configuration/mcp`, `GET /.well-known/openid-configuration`, `POST /api/auth/login`, `POST /api/auth/verify-email`, `POST /api/auth/verify-email/resend`, `POST /api/auth/forgot-password`, `POST /api/auth/reset-password`, `GET /api/auth/signup/config`, `GET /api/auth/signup/challenge`, `POST /api/auth/signup`, `GET /api/auth/demo`, `POST /api/auth/demo`, `GET /api/legal/terms`, `GET /api/legal/privacy`
- **self** (23): `POST /api/auth/logout`, `GET /api/auth/me`, `DELETE /api/auth/me`, `POST /api/auth/password`, `GET /api/auth/tokens`, `POST /api/auth/tokens`, `DELETE /api/auth/tokens/{token_id}`, `GET /api/oauth/requests/{request_id}`, `POST /api/oauth/requests/{request_id}/approve`, `POST /api/oauth/requests/{request_id}/deny`, `GET /api/oauth/grants`, `DELETE /api/oauth/grants/{grant_id}`, `POST /api/auth/active-household`, `GET /api/households`, `POST /api/households`, `POST /api/invites/preview`, `POST /api/invites/accept`, `GET /api/settings`, `PUT /api/settings`, `PUT /api/settings/appearance`, `PUT /api/settings/ask-profile`, `PUT /api/settings/kind-colors`, `PUT /api/settings/notifications`
- **viewer** (56): `MOUNT /mcp`, `GET /api/household`, `POST /api/household/leave`, `GET /api/household/email`, `GET /api/documents`, `GET /api/documents/deleted`, `GET /api/documents/{document_id}`, `GET /api/documents/{document_id}/markdown`, `GET /api/documents/{document_id}/original`, `GET /api/documents/{document_id}/searchable.pdf`, `GET /api/documents/{document_id}/thumbnail`, `GET /api/notes/{document_id}/versions`, `GET /api/documents/{document_id}/payment`, `GET /api/payments/duplicates`, `GET /api/stats/documents-over-time`, `GET /api/spending`, `GET /api/spending/{chart_id}`, `GET /api/spending/{chart_id}/data`, `GET /api/spending/{chart_id}/cell`, `GET /api/spending/{chart_id}/footer/{bucket}`, `POST /api/spending/preview`, `POST /api/spending/draft`, `GET /api/documents/{document_id}/spend-lines`, `GET /api/documents/{document_id}/comments`, `GET /api/facets`, `GET /api/facets/counts`, `GET /api/facets/label-counts`, `GET /api/documents/{document_id}/labels`, `GET /api/facet-suggestions`, `GET /api/kinds`, `GET /api/senders`, `GET /api/recipients`, `GET /api/tags`, `GET /api/projects`, `GET /api/projects/{slug}`, `GET /api/matters`, `GET /api/matters/{slug}`, `GET /api/saved-views`, `POST /api/saved-views`, `PATCH /api/saved-views/{view_id}`, `DELETE /api/saved-views/{view_id}`, `POST /api/saved-views/reorder`, `GET /api/jobs`, `GET /api/jobs/task-names`, `GET /api/held-emails`, `GET /api/held-emails/{held_email_id}`, `GET /api/events`, `GET /api/settings/email-triage`, `GET /api/settings/email-triage/recent-skips`, `GET /api/settings/llm-backends`, `POST /api/ask`, `GET /api/ask/threads`, `GET /api/ask/threads/{thread_id}`, `PATCH /api/ask/threads/{thread_id}`, `DELETE /api/ask/threads/{thread_id}`, `GET /api/admin/fx-rates`
- **member** (37): `GET /api/household/members`, `GET /api/household/ai-usage`, `GET /api/household/storage`, `POST /api/documents`, `PATCH /api/documents/{document_id}`, `DELETE /api/documents/{document_id}`, `POST /api/documents/{document_id}/restore`, `POST /api/documents/{document_id}/extract`, `POST /api/documents/{document_id}/verify`, `POST /api/documents/{document_id}/findings/resolve`, `POST /api/documents/{document_id}/findings/reopen`, `POST /api/notes`, `PATCH /api/notes/{document_id}`, `POST /api/notes/{document_id}/versions/{version_no}/restore`, `POST /api/payments/merge`, `POST /api/payments/split`, `POST /api/spending`, `PATCH /api/spending/{chart_id}`, `DELETE /api/spending/{chart_id}`, `PUT /api/documents/{document_id}/spend-lines`, `DELETE /api/documents/{document_id}/spend-lines`, `POST /api/documents/{document_id}/comments`, `PATCH /api/documents/{document_id}/comments/{comment_id}`, `DELETE /api/documents/{document_id}/comments/{comment_id}`, `POST /api/facets`, `POST /api/facets/{facet_key}/values`, `PUT /api/documents/{document_id}/labels`, `POST /api/facet-suggestions/{suggestion_id}/accept`, `POST /api/facet-suggestions/{suggestion_id}/dismiss`, `POST /api/kinds`, `PATCH /api/senders/{sender_id}`, `POST /api/projects`, `POST /api/matters`, `POST /api/held-emails/{held_email_id}/ingest`, `POST /api/held-emails/{held_email_id}/dismiss`, `POST /api/admin/recipients`, `POST /api/admin/senders`
- **household_admin** (27): `PATCH /api/household`, `PATCH /api/household/members/{user_id}`, `DELETE /api/household/members/{user_id}`, `GET /api/household/invites`, `POST /api/household/invites`, `DELETE /api/household/invites/{invite_id}`, `GET /api/household/pdf-passwords`, `PUT /api/household/pdf-passwords`, `POST /api/household/email/rotate`, `PUT /api/household/email/senders`, `DELETE /api/documents/{document_id}/permanent`, `PATCH /api/facets/{facet_key}/values/{value_key}`, `POST /api/facets/{facet_key}/values/{value_key}/aliases`, `POST /api/facets/{facet_key}/values/{value_key}/merge`, `DELETE /api/facets/{facet_key}/values/{value_key}`, `PATCH /api/projects/{slug}`, `DELETE /api/projects/{slug}`, `PATCH /api/matters/{slug}`, `DELETE /api/matters/{slug}`, `PATCH /api/admin/recipients/{recipient_id}`, `DELETE /api/admin/recipients/{recipient_id}`, `PATCH /api/admin/senders/{sender_id}`, `DELETE /api/admin/senders/{sender_id}`, `PATCH /api/admin/kinds/{slug}`, `DELETE /api/admin/kinds/{slug}`, `GET /api/admin/currencies`, `POST /api/admin/currencies/normalize`
- **household_owner** (5): `POST /api/household/export`, `GET /api/household/exports`, `GET /api/household/exports/{export_id}`, `GET /api/household/exports/{export_id}/download`, `DELETE /api/household`
- **operator** (18): `GET /openapi.json`, `GET /docs`, `GET /redoc`, `PUT /api/settings/llm-backends/{surface}`, `DELETE /api/settings/llm-backends/{surface}`, `GET /api/admin/llm-backends`, `GET /api/admin/system`, `GET /api/admin/architecture`, `GET /api/admin/coverage`, `GET /api/admin/users`, `POST /api/admin/users`, `PATCH /api/admin/users/{user_id}`, `DELETE /api/admin/users/{user_id}`, `GET /api/admin/ai-usage`, `PATCH /api/admin/households/{household_id}/ai-cap`, `GET /api/admin/storage`, `PATCH /api/admin/households/{household_id}/storage-quota`, `POST /api/admin/fx-rates`
<!-- route-policy:end -->

The three `/api/auth/signup` routes answer `404` while `LIBRARY_SIGNUP_ENABLED`
is off, its default ([accounts.md §1.7](accounts.md)). The two
`/api/auth/demo` routes answer `404` while `LIBRARY_DEMO_ENABLED` is off, its
default, or while there is no demo household ([api.md §1.9.10](api.md)).

**Demo accounts.** A demo account (`users.is_demo`) is a throwaway viewer of
the public demo's household (`households.is_demo`, at most one), made for one
visit. On top of a viewer's role, the gate refuses it these routes with
`403` and `{"detail": "Not available in the demo."}`, before its role is
checked (`DEMO_DENIED` in `route_policy.py`):

<!-- demo-denied:start -->
- `POST /api/households`, `POST /api/invites/accept`: owning or joining
  another household.
- `POST /api/auth/tokens`, `POST /api/oauth/requests/{request_id}/approve`,
  `MOUNT /mcp`: a credential that outlives the visit. The MCP server refuses
  a demo account's token on every tool call too.
- `POST /api/auth/password`: a reusable login.
- `PUT /api/settings/notifications`: outbound push notifications.
- `GET /api/settings/email-triage`, `GET /api/settings/llm-backends`: the
  instance's mail-in and model set-up.
- `GET /api/household/email`: the demo household's mail-in address. It has
  none in any case: no address is made for the demo household, so its other
  members read `null`.
<!-- demo-denied:end -->

Every other `public`, `self` and `viewer` route is in `DEMO_ALLOWED`, and
`tests/test_route_policy.py` fails while one of them is in neither list, so a
new route needs a demo decision. A demo account added to a household gets no
recipient in its vocabulary.

### 1.1.4 Members, invites and the last owner

A household's members are managed in the household ([api.md §1.26](api.md));
the operator's tools above add them from outside.

- **Who manages whom.** An owner changes anyone's role and removes anyone.
  An admin changes the role of, and removes, members and viewers, and may
  make them admins; an admin cannot touch another admin or an owner, or make
  anyone an owner. `households.service.management_refusal` is the rule.
- **The last owner.** A household always keeps an owner: its only owner
  cannot leave, be demoted or be removed (`409`). Make someone else an owner
  first. Each change takes a transaction lock for the household
  (`pg_advisory_xact_lock(MEMBERSHIP_LOCK_KEY, household)`) before counting
  owners, so two owners leaving at once leave one.
- **Leaving and removal revoke.** The user's API tokens and MCP connections
  for the household (and any tied to no household) are revoked, and a
  browser session working in it forgets it. Their other households' are
  untouched.
- **Invites.** An admin invites by email with a role (`admin`, `member` or
  `viewer`; never `owner`). The invite holds a 256-bit token, shown once as a
  link and stored only as its SHA-256, and is pending for seven days. The
  invitee, signed in, opens the link: they see the household's name and the
  role, and accept to join. The link is also mailed to the invite's address
  when mail is on. Accepting needs a verified account email equal to the
  invite's; an account made before accounts had an email has none and
  accepts by token alone (`households.invites.email_refusal`,
  [accounts.md §1.4](accounts.md)). A household makes at most 20 invites a
  day, and one address gets at most 3 a day from all households: past either,
  the invite is refused with `429`.
- **Switching.** A user in several households switches the household their
  browser session works in; an API token keeps the one it was made in
  ([api.md §1.26.1](api.md)).

An invitee is not a member, so row-level security hides the invite from
their session. `household_invite_by_token(digest)`, a security-definer
function (migration 0055) owned by `library_system`, answers for the one
SHA-256 it is given with the invite's id, household, role and state, never
its email or inviter. Accepting then works in the invite's household for the
rest of its transaction (`tenancy.transaction_in_household`), so the invite,
the membership and the recipient are written under that household's own
policy.

### 1.1.5 Export, erasure, reset and deleting an account

All four are irreversible except the export, and none of them can be undone
by the operator either: erased rows and files are gone, so restore a backup
([deployment.md §1.6](deployment.md)) if one was a mistake.

**Exporting a household** (an owner, `POST /api/household/export`,
[api.md §1.26.4](api.md)). A background job writes one zip file: every row
of the household as JSON, its stored files, its members' names and roles,
and the exporter's own Ask conversations and saved views (never another
member's). Embeddings, search vectors and invite tokens, the household's
PDF passwords and its mail-in token are left out: they are derived or secret.
Its allowed mail senders are in it. The file is kept under the household's own storage
root (`households/<h>/exports/`) and only the owner who asked for it can
download it, for seven days. A daily job deletes expired exports.

**Erasing a household** (an owner, `DELETE /api/household` with the
household's exact name typed as confirmation, [api.md §1.26.5](api.md)).
From that moment the household is gone for everyone: no member can work in
it, switch to it, upload, ask, or reach it over MCP, the mailbox stops filing
into it, and its jobs stop. A background job then:

1. deletes the household's queued jobs, and waits for any running one to
   finish (up to 30 minutes; after that it goes on);
2. revokes every member's API tokens, MCP connections and browser-session
   choice of the household;
3. deletes every row of the household: documents and everything under them,
   the vocabulary, charts, held mail, Ask conversations, saved views,
   invites, exports, settings, PDF passwords, mail-in address and allowed
   senders (mail still sent to the address goes to the Rejected folder);
4. removes the household's storage root, `households/<h>/`, and nothing
   outside it;
5. removes the memberships and the household itself;
6. writes one log line with the household's id and how many rows, members
   and files went. No name, email or title.

Kept: the members' accounts (each keeps their other households), and the AI
spend ledger's rows for the household, which hold the household's id, dates,
models, tokens and cost and no content (§1.1.6). If the job
stops halfway it is run again (an hourly job requeues any erasure left
unfinished), and it finishes from where it stopped.

Household 1 may still hold files in the layout from before households had
roots (`originals/` and `derived/` directly under the data directory, which
belong to household 1). Library refuses to erase household 1 until
`library storage adopt-legacy` has moved them ([deployment.md
§1.7.4](deployment.md)), rather than leave them behind or guess which are
its.

**Resetting a household** (the operator, from the host). For a demonstration
household that should start clean again:

```bash
library household reset --household 7 --confirm "Example household"
```

It deletes the household's content as erasure does (rows and stored files,
its exports and queued jobs) and keeps the household, its members, their
credentials, its invites, its settings, its PDF passwords, its mail-in
address and its allowed senders. Then it seeds the default kinds,
the facet vocabulary and every member's recipient again, so the household is
usable at once. `--confirm` must be the household's exact name. It refuses
while a job of the household is running. It removes the reset documents'
files from the household's root only. The deletion runs in one transaction that holds the household's
row, so an upload made meanwhile waits for it and lands in the clean
household.

**Deleting your own account** (anyone signed in, `DELETE /api/auth/me` with
their password, [api.md §1.9.7](api.md)). Refused (`409`) while you are the
only owner of a household that has other members: make one of them an owner
first, or remove them. Refused too for the last active operator: make
someone else the operator first (§1.1.1). Otherwise:

- each household where you are the only member is erased, as above;
- your Ask conversations and saved views are deleted in every household, and
  so are your exports, your sessions, API tokens, MCP connections and known
  devices;
- your memberships go, and in the households that remain your documents,
  notes, comments and held mail stay, with no author (they belong to the
  household, not to you), and your recipient there stays, unlinked;
- your account itself is deleted.

The operator's `DELETE /api/admin/users/{id}` deletes an account the same
way at the database level, but erases no household: use the account
deletion above, or erase the households first.

### 1.1.6 AI spend and each household's monthly cap

Every model call is a row of the AI spend ledger, and each household's
month is capped ([llm-backends.md §9](llm-backends.md)):

- **Any member** (a viewer excepted) sees the household's month, settled and
  reserved, its cap and the spend by surface (`GET /api/household/ai-usage`).
- **The operator** sees every household's month, erased households and the
  evaluation commands included (`GET /api/admin/ai-usage`), and sets one
  household's cap (`PATCH /api/admin/households/{id}/ai-cap`, `null` for the
  default `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD`). A household admin cannot
  raise their own cap.

A household over its cap gets no model call: background work records a skip,
and Ask and chart drafting answer `429`. The other households carry on. The
month starts at midnight in Amsterdam on the 1st, for every household, and the
instance's daily budgets start their day at midnight there too.

### 1.1.7 Storage and each household's quota

Each household may keep at most so many bytes of stored originals and so many
documents (`library.households.quota`):

- **What counts.** Every document of the household, notes included, and the
  ones in the trash too, because their files stay on disk until they are
  deleted for good (`DELETE /api/documents/{id}/permanent`, or the 30-day
  purge). A document's size is its stored original (`documents.size_bytes`),
  not its thumbnails or other derived files. Exports do not count, so a
  household at its limit can still export its data to leave.
- **The limits.** `LIBRARY_HOUSEHOLD_STORAGE_QUOTA_BYTES` (default 5 GB) and
  `LIBRARY_HOUSEHOLD_DOCUMENT_QUOTA` (default 10,000), unless the operator set
  the household's own. `0`, in a setting or an override, is no limit.
  Household 1, the operator's own, starts with no limit (migration 0063).
- **Any member** (a viewer excepted) sees the household's use and limits
  (`GET /api/household/storage`).
- **The operator** sees every household's (`GET /api/admin/storage`) and sets
  one household's limits (`PATCH /api/admin/households/{id}/storage-quota`,
  `null` for the default and `0` for none). A household admin cannot raise
  their own.

A new file or note that would take the household past either limit is refused
before anything is stored, and nothing the household holds changes:

| Channel | Over the quota |
| --- | --- |
| Upload, note (create, or an edit that grows it) | `403` with `code: household_storage_full` and a `detail` that says how full the household is ([api.md §1.2](api.md)) |
| MCP `ingest_document`, `create_note` | A tool error with the same text |
| Mail | Held for review as `quota_exceeded`, before the label pass, so it costs no model call; **ingest anyway** files it once there is room |
| Inbox folder | Moved to `failed/`, as any refused file is |

A duplicate stores nothing and is never refused, and a note edit that shrinks
it always goes through. Lowering a limit below what a household holds removes
nothing: its next new file is refused until it is back under. Two uploads at
once may both pass and go over by one file each.

Documents filed before sizes were kept count as 0 bytes until
`library storage backfill-sizes` reads their files. Run it once after the
upgrade; it is safe to run again, and reports any document whose file is
missing.

### 1.1.8 The public demo

The public demo is one household of made-up documents that any stranger can
try without an account. "Try the demo" on the sign-in page makes a throwaway
viewer account for the visit (a demo account, §1.1.3), and every day the
household goes back to its seeded state and every demo account is deleted.
The operator runs all of it from the host, in the worker container, which has
the system role (`docker compose exec worker library demo ...`).

**Setting it up.** Once per instance:

```bash
library demo setup
# Demo library set up: household 7, 24 documents, 2 notes, 2 charts. Thumbnails and embeddings are queued.
```

It makes:

- **An owner that cannot sign in.** An account named "Demo owner"
  (username `demo-owner`) with no email, a password nobody knows, and
  disabled. It is not a demo account, so the daily reset keeps it, and it
  is the household's only owner, so the household never runs out of members.
  Its name is a recipient in the household's vocabulary, as every member's
  is. You are not made a member: your name would then be a recipient every
  visitor sees.
- **The household "Demo library".** It is marked as the demo
  (`households.is_demo`; at most one household is), has no mail-in address,
  and does not run Ask on your Claude subscription.
- **Its AI caps.** $2.00 a day, which is the cap that binds, and $62.00 a
  month, 31 days of the daily one. Visitors get Ask, and when the
  day's $2.00 is spent Ask answers `429` until midnight in Amsterdam
  ([llm-backends.md §9.3](llm-backends.md)). The monthly one changes with
  `PATCH /api/admin/households/{id}/ai-cap` (§1.1.6). The daily one has no
  route or command yet: change it in the database
  (`UPDATE households SET daily_ai_cap_usd = 3.00 WHERE is_demo`), or set it
  to `NULL` for no daily cap.
- **The archive.** 24 documents in Dutch and English, rendered as PDFs at
  seed time and filed without a model call, plus two notes and two saved
  charts. Their dates move with the seeding day, so the newest is one to five
  weeks old. The worker then makes their thumbnails and embeddings, which
  costs no AI spend either.

It refuses while a demo household exists, or a user named `demo-owner`
does, and says what to do.

**Letting visitors in.** Visitors reach the demo only while
`LIBRARY_DEMO_ENABLED` is on ([deployment.md §1.5.7](deployment.md), which
also has the per-visitor limits and why they need the real client address).
With it off, the sign-in page offers no "Try the demo", `POST /api/auth/demo`
answers `404`, and the daily reset does nothing. The api and the worker
read the setting when they start, so recreate both after changing it
(`docker compose up -d api worker`; a plain `restart` keeps the old
environment).

**The daily reset.** The worker's `demo_reset` task runs at 08:07 UTC
(09:07 in Amsterdam in winter, 10:07 in summer) while `LIBRARY_DEMO_ENABLED`
is on ([jobs-and-notifications.md §1.2.3](jobs-and-notifications.md)). It runs
by day because it writes to the document store, and at night that wakes a
host's sleeping disks. A visitor who is in the demo at that moment is signed
out. The task:

1. deletes every demo account, and with it each account's sessions, API
   tokens, MCP connections, Ask conversations and saved views;
2. waits up to 10 minutes for the demo household's running jobs;
3. resets the household (§1.1.5): its documents, notes, files, vocabulary,
   charts and held mail go, and its starter kinds, facets and the owner's
   recipient come back;
4. deletes its mail-in tokens and allowed senders, which a plain reset
   keeps;
5. seeds the archive again and queues its thumbnails and embeddings;
6. logs one line, `demo reset: household_id=<h> demo_accounts_deleted=<n> ...`,
   with counts only.

It keeps the household, its owner, its caps, and the AI spend ledger, so
spend from before the reset still counts against the day's cap. If a job of
the household is still running after the 10 minutes, the accounts are gone
but the content is not reset: the task fails, so it shows on the Jobs page,
and the log has `demo reset: refused`. Run the reset by hand then, or wait for
the next day. An account whose deletion is refused is kept and logged as
`demo reset: kept demo account user_id=<id>`; that is a bug to look into.

**By hand.** These run whether or not `LIBRARY_DEMO_ENABLED` is on:

```bash
library demo reset    # the daily reset, now
library demo seed     # seed the demo household again, once it is empty
```

`library demo seed` refuses a demo household that holds a document or a
chart; `library demo reset` empties it first.

**Turning it off.** Set `LIBRARY_DEMO_ENABLED=false` and recreate the api
and the worker. New visitors get no demo, and the reset stops running. Accounts made before stay
until the demo is reset or removed, and each one's session lasts as any
session does.

**Removing it.** Turn it off first, then:

```bash
library demo remove --confirm "Demo library"
```

It deletes every demo account and the demo owner, which marks the household
for erasure, and queues its erasure job. That job removes the household's
rows and files as any erasure does (§1.1.5); its AI spend ledger rows stay.
`library demo setup` makes a new one once the erasure has finished.

## 1.2 What the roles gate

### 1.2.1 Project and matter mutations

Projects and business **matters** (§1.2.7) belong to a household and are
shared by its members, so changing one affects everyone in that household and
no one outside it. A slug is unique within its household: two households can
each have a project `renovation`, and each sees only its own.
`POST /api/projects` and `POST /api/matters` are for members;
`PATCH`/`DELETE /api/projects/{slug}` and `/api/matters/{slug}` are for
household admins; `GET /api/projects*` and `GET /api/matters*` are open to
every member, a viewer included (they still filter and assign documents).

Members also create projects and matters by use: the document edit path
(`documents_service.apply_document_update`, reached from
`PATCH /api/documents/{id}`, an Ask metadata edit and the MCP
`update_document_metadata` tool) resolves each name through
`get_or_create_project` / `get_or_create_matter`, so naming one that does not
exist yet creates it. Kinds, senders, recipients and tags are created the
same way. Only changing or deleting an existing one needs a household admin.
Ordinary per-user or recoverable actions (document soft-delete, notes, uploads,
settings, Ask threads) are open to members, and the per-user ones to viewers
too — only shared, destructive or instance-wide operations are gated higher.

### 1.2.2 The admin API (`/api/admin/*`)

Each row says who may call it (§1.1.3): the operator, a household admin or a
member. The prefix is historical: not everything under it is the operator's.

| Endpoint | Who | Returns |
|---|---|---|
| `GET /api/admin/system` | operator | app version + git sha, redacted operational config, deployment topology, live DB stats (documents by status, users, job-queue depth, total extraction spend) |
| `GET /api/admin/architecture` | operator | `docs/architecture.md` + `docs/ingestion.md` as markdown (rendered client-side) |
| `GET /api/admin/coverage` | operator | backend + frontend coverage % vs gate, plus per-file detail (file counts, lowest-covered files), from the CI-baked summary (§1.4) |
| `GET /api/admin/users` | operator | every user (role + active state, no secrets) |
| `POST /api/admin/users` | operator | create a user (optionally the operator) in one household: a new one they own, an existing one by id, or else the one the request works in (§1.1.1); also links a recipient there (§1.2.4). In an existing household the role defaults to owner when created as the operator, else member. The password must pass the policy in [api.md §1.9](api.md) (15 to 64 characters, not a common or breached password); one that fails gets a `422` whose `detail` says why, and the Users panel shows it |
| `PATCH /api/admin/users/{id}` | operator | make or unmake the operator, and activate/deactivate |
| `DELETE /api/admin/users/{id}` | operator | delete a user (guarded: not yourself, not the last operator) (§1.2.4) |
| `POST /api/admin/recipients` | member | create a recipient (dedupes case-insensitively) (§1.2.3) |
| `PATCH /api/admin/recipients/{id}` | household admin | rename a recipient, or merge it into another (§1.2.3) |
| `DELETE /api/admin/recipients/{id}` | household admin | delete a recipient, reassigning its documents first (§1.2.3) |
| `POST` / `PATCH` / `DELETE /api/admin/senders[/{id}]` | member to create, household admin to rename or delete | senders: create / rename-or-merge / reassign-then-delete — identical contract to recipients (§1.2.3) |
| `PATCH` / `DELETE /api/admin/kinds/{slug}` | household admin | kinds (slug-keyed): change the display name or the hint extraction reads (no merge), or reassign-then-delete by slug (§1.2.3) |
| `GET /api/admin/currencies` | household admin | distinct currency codes in use, with document counts (§1.2.5) |
| `POST /api/admin/currencies/normalize` | household admin | rename a currency code across the household's documents (§1.2.5) |
| `GET /api/admin/fx-rates` | any member, a viewer included | FX-rate seeding status per in-use currency (§1.2.6) |
| `POST /api/admin/fx-rates` | operator | seed an FX rate (live fetch or manual entry) so conversion resolves (§1.2.6) |
| `GET /api/admin/ai-usage` | operator | every household's AI spend this month and its cap (§1.1.6) |
| `PATCH /api/admin/households/{id}/ai-cap` | operator | set one household's monthly AI cap, or `null` for the default (§1.1.6) |
| `GET /api/admin/storage` | operator | every household's storage use and limits (§1.1.7) |
| `PATCH /api/admin/households/{id}/storage-quota` | operator | set one household's storage limits, `null` for the default and `0` for none (§1.1.7) |
| `GET /api/admin/llm-backends` | operator | the instance's LLM backend per surface, for the Admin view ([llm-backends.md §4.1](llm-backends.md)) |

The system config view only exposes a curated, secret-free subset of settings —
never API keys, passwords, or internal URLs. All reference-entity mutations
(senders/kinds/recipients) and currency normalisation serialise on transaction-scoped
advisory locks (kinds/senders/recipients share one; currency uses its own) so
concurrent admin edits can't interleave. Both locks are per household: each
is taken as the two-key form `pg_advisory_xact_lock(key, household_id)`, so
two households' edits never wait on each other. The user-account mutations
keep an instance-wide lock of their own, since accounts belong to no
household.

**Last-operator protection:** `PATCH` refuses (409) any change that would leave
zero active operators, so an operator cannot lock everyone out. Deactivating a user
also revokes their sessions, API tokens and OAuth connected apps (same as
`library user disable`).

### 1.2.3 Recipient (metadata) management

Recipients, senders and kinds belong to a household and are shared by its
members, so curating them (fixing typos, folding duplicates, removing dead
entries) is for household admins; creating one is for any member. A recipient or sender name, and a kind slug, is unique
within its household, not across the instance: a rename collides, or merges,
only with a row of the same household, and a reassignment target must be in
the same household too (another household's id or slug is answered as
unknown). A new household starts with the default kinds (the sixteen
`extraction/schema.py` lists) and the shipped facet vocabulary
([facets.md](facets.md) §2), seeded by
`library.households.seed.seed_household`; it starts with no senders, tags,
projects or matters, and with no recipient but its founding member's, when
it is seeded with one. Two endpoints back the
**Taxonomy** tab of `/household` (§1.3); the services live in `library/taxonomy.py` and own
their own transaction (a single commit per call). Document counts here exclude
soft-deleted documents (matching `GET /api/recipients`), but every reassignment
moves **all** rows — soft-deleted included — so nothing is left orphaned by the
`recipient_id` FK's `ON DELETE SET NULL`.

**Rename / merge** — `PATCH /api/admin/recipients/{id}` with `{name, merge?}`:

- The name is trimmed; a blank name is rejected (`400`).
- The collision check is **case-insensitive and excludes the recipient itself**,
  so a pure casing change (e.g. `john` → `John`) renames in place rather than
  reporting a self-collision.
- If the new name matches **another** recipient and `merge` is not set, the call
  returns `409` whose flat (top-level) body carries the target's `target_id`,
  `target_name`, and `target_document_count` so the UI can warn before merging.
- Re-sending with `merge=true` reassigns this recipient's documents onto the
  target and deletes this recipient (the target row is returned).

**Reassign-then-delete** — `DELETE /api/admin/recipients/{id}` with an optional
`reassign_to` query param that is **three-state**:

- **omitted** — a recipient with zero documents is deleted outright; an in-use
  recipient returns `409` (`document_count`) rather than silently nulling FKs.
- **`reassign_to=<id>`** — move this recipient's documents to that recipient,
  then delete. Targeting itself is `400`; an unknown target is `404`.
- **`reassign_to=`** (empty / `null`) — clear the recipient on its documents
  (set to NULL), then delete.

These mutations move the FK directly; they bypass per-document
`extra["user_edited_fields"]` locks (the recipient row is being deleted, so its
documents must move regardless). After any mutation the frontend refreshes the
shared taxonomy cache so other views' recipient dropdowns/filters update.

**Senders and kinds** get the same treatment from the same Taxonomy tab.
**Senders** (`POST/PATCH/DELETE /api/admin/senders`) are id-keyed and behave
exactly like recipients (create/dedupe, rename-or-merge, reassign-then-delete;
`Document.sender_id` is `ON DELETE SET NULL`). **Kinds**
(`PATCH/DELETE /api/admin/kinds/{slug}`) are keyed by their stable `slug`,
unique within the household: `PATCH` changes the **display name, the hint extraction reads, or both**
(the slug never changes, and a name collision with another kind is refused — there is no kind merge), and
delete reassigns documents to another kind **by slug**. Create for kinds stays on
the public `POST /api/kinds`. Deleting any reference row never deletes documents
— it only nulls their pointer.

### 1.2.4 Users ↔ recipients (auto-link, dual-name matching, delete)

Each user is paired with a **recipient** (the "who a document is addressed to"
lookup, §1.2.3) in each household they belong to, via `recipients.user_id`
(nullable FK → `users.id`, `ON DELETE SET NULL`, migration `0020`), at most one
per household (`UNIQUE (household_id, user_id)`, migration `0053`). This lets
one recipient row stand in for a member under either of their names, and a
user in two households has a recipient in each.

- **Auto-create on user create.** `POST /api/admin/users` (and `library user
  add`) upsert a recipient named by the user's **display name** — falling back
  to the **username** when the display name is empty — and link it via
  `user_id`, in the household the user joins. If a recipient with that name
  already exists there *unlinked*, it is adopted (its `user_id` is set) rather
  than duplicated. No recipient is made in a household the user is not a
  member of.
- **Dual-name matching at ingestion.** When extraction resolves a document's
  recipient, a name matching the **username OR display name** of a member of
  the document's household (case-insensitive) resolves to that member's
  recipient in the household (created or adopted as needed). A user of
  another household never matches; when two members match, the lower user
  id wins. So a document addressed to `john` and one addressed to
  `John Smith` both land on the same recipient when that user has username
  `john` / display name `John Smith`. A name that matches **no** user is created
  as a plain recipient **only when the extraction is high-confidence** (rung 1 of
  the recipient ladder — see ingestion.md, "Applying results"); a low-confidence
  unmatched name is dropped so it can't seed a junk row. The manual PATCH edit
  path still creates unconditionally.

**Delete a user** — `DELETE /api/admin/users/{id}`:

- Deleting **yourself** is rejected (`400`): the operator cannot remove their
  own account out from under their session.
- Deleting the **last active operator** is rejected (`409`), mirroring the
  last-operator `PATCH` guard, so the instance is never left without an
  operator. The guard is serialised by the same advisory lock as flag changes.
- A user's linked recipient **survives** the delete — the `ON DELETE SET NULL`
  FK just unlinks it (`user_id` → NULL), so documents addressed to that person
  stay addressed. Deletion of the user row itself is irreversible (sessions and
  API tokens cascade away with it).

### 1.2.5 Currency normalisation

Currency is a free-text `CHAR(3)` code carried by `documents`, not a reference
table, so it can't just be CRUDed. The Taxonomy tab's **Currencies** card lists
the distinct codes the household uses (`GET /api/admin/currencies`) and offers a
**normalise** action (`POST /api/admin/currencies/normalize`,
`{from_code, to_code}`) that renames a code across the household's documents at
once, in one transaction under a dedicated advisory lock. Both work in the
household the request works in: the counts are that household's documents, and
a rename leaves every other household's documents on the old code. Both need a
household admin (§1.1.2).

- **Plain rewrite** — a single `UPDATE documents` of the household's documents.
  `counts.documents` reports the rows changed.
- **`fx_rates` untouched** — FX rate rows are never merged across codes; if the
  target has no rate row the result flags `fx_rate_missing` so the admin knows FX
  conversion for it is unavailable until a rate is seeded.

`documents` is the only table the rename writes, so it never conflicts.

Codes are validated as `^[A-Z]{3}$` (upper-cased first); a no-op rename (same
code) is a `400`, and a malformed code a `422`. The admin UI still shows a
confirm step before running — the rewrite spans every document of the household and there is no
per-document undo — and then surfaces the row count and the FX warning. See
docs/api.md §1.18.6 for the exact response shapes.

### 1.2.6 FX rates (seeding conversion)

Cross-currency amounts convert through a stored USD rate (`fx_rates`, base = USD;
`rate_to_base` is the value of one unit in USD). A **single** row per currency is
enough — `library.fx` falls back to the nearest-date rate for any document. The
Currencies card's **FX rates** subsection (`GET /api/admin/fx-rates`) lists every
code the household uses, with its count of the household's documents and its
status (the rates themselves are instance-wide reference data): **base** (USD, always 1.0, never seeded), a seeded
**rate + as-of date** (with a *Refresh*), or **No rate** with two ways to seed
one (`POST /api/admin/fx-rates`, upsert on `(currency, as_of)`, today by default):

- **Fetch rate** (`source: "live"`) — pulls the current rate from a keyless
  provider (`open.er-api.com`, config `fx_api_url`/`fx_api_timeout_s`), inverting
  its USD→X rate to USD-per-unit.
- **Enter manually** (`source: "manual"`) — type the USD-per-unit rate. This is
  also the automatic fallback: if the live fetch fails or the provider doesn't
  list the code (a `502`), the manual form opens with the error.

USD is refused (it is the implicit base). See docs/api.md §1.18.7 for shapes.

Any member, a viewer included, may read the status list. Seeding a rate is the
operator's, because every household converts through the same rates; the
**Fetch rate** and **Enter manually** controls show only for the operator.

### 1.2.7 Business matters (curating the vocabulary)

A **matter** is an evergreen subject category — car insurance, health insurance,
subscriptions — a document may belong to any number of. Unlike tags or projects,
matters are filled **automatically**: a per-document LLM classifier auto-files
each document into the matters it clearly belongs to (see docs/ingestion.md,
"Matter classification"). The household's members add to the vocabulary the
classifier chooses from, and its admins curate it.

Matters are managed from the dedicated **`/matters`** page (a route of its own,
not one of the `/admin` tabs). The page itself is open to every member, a
viewer included, who can browse matters and their counts. The **New matter**
button shows for members (`canWrite` in the view) and the edit, archive and
delete controls for household admins (`isHouseholdAdmin`); the endpoints
behind them check the same roles (§1.1.3), so the gate is real on the server,
not just hidden in the UI.
Backed by `POST/PATCH/DELETE /api/matters` (docs/api.md §1.22). You can:

- **Create** a matter (name + optional `hint`), as a member.
- As a household admin, **rename** it — the slug is immutable, so the
  `?matter=` filter and any saved links survive the rename.
- As a household admin, **edit its `hint`.**
- As a household admin, **archive** it (hidden from the pickers and the classifier's vocabulary, but
  membership and links are preserved) or **delete** it (memberships cascade away;
  the documents themselves are untouched).

**The `hint` field** is free text describing what belongs in the matter, and it
is fed verbatim to the classifier (as `slug: name — hint`) to decide membership.
A precise hint ("Motor insurance policies, renewals, claims") files documents
more accurately than a bare name.

**Writing good hints.** The `hint` is the classifier's primary instruction, so
the fastest way to improve accuracy is to make each hint state what belongs *and*
what does not. Precision problems ("car purchases and fines landing in Car
insurance") are usually fixed two ways: give the hint explicit **exclusions**
("motor insurance policies, premiums, renewals, claims — NOT purchases,
servicing, fines, or road tax"), and add the **sibling category** those documents
actually belong to (a "Car / Vehicle" matter) so the model has a correct home for
them instead of the nearest bucket.

**Operational workflow — re-file after a vocabulary change.** The classifier only
runs automatically at ingest, so an existing corpus does not react to a
newly-added matter or an edited hint on its own. After adding/renaming a matter or
changing a hint, re-file existing documents with the CLI:

```bash
# report how many documents would be queued, without enqueuing
library sweep-matters --dry-run
# queue every not-yet-classified document (the default, merge/add-only)
library sweep-matters
# re-classify EVERY non-deleted document, ADD-only (won't undo a wrong membership)
library sweep-matters --all
# re-file from scratch: REPLACE auto-assigned matters with a fresh prediction
library sweep-matters --reclassify
```

Which flag to use:

- **default** — only never-classified documents, merge mode (add-only). For a
  first run or picking up stragglers.
- **`--all`** — the whole corpus, still merge mode. Adds newly-applicable matters
  but **cannot remove** an earlier wrong one.
- **`--reclassify`** — the whole corpus in **replace** mode: each document's
  auto-assigned matters are cleared and re-predicted. **This is the flag for
  correcting mistakes** — the tuning loop is *sharpen a hint → `sweep-matters
  --reclassify` → inspect the homepage buttons → repeat*.

In every mode, a document whose matters were set by hand (via the document
editor) is skipped, so `--reclassify` only ever re-files auto-assigned
memberships and never overwrites your manual curation. The worker must be running
to do the work — the command only enqueues the jobs.

## 1.3 The admin views (frontend)

Two pages, split by who they are for:

- **`/admin` is the operator's** (`AdminView.vue`): it runs the instance, not
  a household. Its tabs are **Users** (promote and demote the operator flag,
  activate, create, delete, with inline last-operator handling; each row
  offers a two-step **Delete** confirm except your own, which shows "You"),
  **AI spend** (§1.1.6), **LLM backend**
  ([llm-backends.md §4.1](llm-backends.md)), **Architecture** (markdown →
  sanitised HTML via the shared marked + DOMPurify pipeline), **Coverage**
  and **System**. The route is `meta.operatorOnly`: the router's `authGuard`
  sends anyone else to the documents, even by deep link, and an operator who
  works in no household still reaches it.
- **`/household` is the household's** (`HouseholdSettingsView.vue`), for the
  household the session works in. Each role sees the tabs it may use:
  **Members**, **Email-in**, **AI usage** and **Email triage** from member up,
  **Invites** and **Taxonomy** from admin up, **Export and delete** for an
  owner. **Taxonomy** is what `/admin` called Metadata: three
  `TaxonomyCrudPanel`s (senders, recipients and kinds, §1.2.3) plus the
  **Currencies** card and the **FX rates** subsection (§1.2.5, §1.2.6). Each
  recipient row has an inline **Rename** (revealing a merge prompt on a `409`
  collision) and an inline **Delete** (with a reassign-target picker for
  in-use recipients); senders behave the same way, and kinds have an
  inline **Edit** (name and hint, no merge). A link can open a tab directly: `/household?tab=ai-usage`.

Settings (`/settings`) keeps only what is the user's own.

The frontend reads both from `GET /api/auth/me` (`is_operator`, and
`active_household.role`) through the auth store's `isOperator`,
`isHouseholdAdmin`, `canWrite` and `canAdminister`. Other screens still show
controls a role cannot use, such as the vocabulary panel's rename and merge
for a member or Delete forever in Recently Deleted; the server refuses them
with the `403` of [api.md §1.9.6](api.md), which those screens show.

## 1.4 Test-coverage pipeline

Coverage figures only exist as CI artifacts, not at runtime, so CI bakes them
into the image:

1. The backend and frontend jobs produce `coverage.json` and
   `frontend/coverage/coverage-summary.json`.
2. The image build job runs `scripts/coverage_summary.py` to merge them into a
   single `coverage-summary.json`, written into the build context. Each side
   (`backend`, `frontend`) carries its headline `pct` and `threshold` plus
   per-file detail: `files_total`, `files_below_gate`, and `worst_files` (the
   up-to-`MAX_WORST_FILES` lowest-covered files, ascending, each `{path, pct}`).
   **The two sides gate at different numbers**: backend **93%**
   (`fail_under` in `pyproject.toml`), frontend **85%** lines/statements/functions
   and 75% branches (`frontend/vitest.config.ts`). The backend figure was
   re-baselined from 85 once its coverage tracer was corrected — SQLAlchemy's
   asyncio layer runs ORM work inside a greenlet and the old C tracer lost
   coverage across the switch, so async handler bodies read as uncovered and the
   real total was ~6 points higher than reported. At 85 the gate had ten points
   of slack. The correction is now `core = "sysmon"` in `pyproject.toml`, not
   the `concurrency = ["greenlet", "thread"]` it originally shipped as: both
   report the same 95%, but declaring a concurrency mode forces the C tracer and
   made the backend suite take ~75% longer (551s against 310s over the full
   suite). `tests/test_coverage_config.py` guards the setting, since losing it
   changes no test result and shows up only in CI wall clock.
   The summary also carries `test_types` — the four kinds of test the CI
   pipeline runs (`backend`/`frontend` unit suites with line coverage, plus
   `e2e` (Playwright) and `compose-smoke`, which are pass/fail gates with no line
   coverage; `has_coverage` distinguishes them). The top level also has
   `generated_at` and `git_sha`. Older summaries without `test_types` or per-file
   detail still validate (those fields default to empty/null).
3. The `Dockerfile` `COPY`s it to `/app/coverage-summary.json` (the default
   `LIBRARY_COVERAGE_SUMMARY_PATH`) and sets `LIBRARY_GIT_SHA` from a build arg.
4. `GET /api/admin/coverage` reads that file; when absent (local dev) it reports
   `available: false`. The Coverage view renders one card per CI **test type**
   (in pipeline order): the two unit suites show the headline %, a gate
   **Pass / Below gate** badge, file counts and the lowest-covered files; `e2e`
   and `compose-smoke` show what they exercise and a **CI gate** badge (no line
   coverage). A footer records when/which build produced the numbers.

## 1.5 Configuration

| Setting (env `LIBRARY_*`) | Default | Purpose |
|---|---|---|
| `git_sha` | unset | build commit, shown in the System view (set by the image build) |
| `coverage_summary_path` | `coverage-summary.json` | where `GET /api/admin/coverage` reads from |
| `docs_dir` | `docs` | where the Architecture view reads markdown from |
