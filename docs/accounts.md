# Accounts: email, verification and passwords

**Status:** active. **Last updated:** 2026-12-04 (§1.7: the purge runs at the periodic priority). Earlier, 2026-12-03 (§1.7: signup refuses cookies that are not `Secure`, bar a local test stack. Earlier the same day: §1.1: `user set-email` on an account from signup; §1.2: two links of one account used at once; §1.3 and §1.5: invites capped at the route; §1.7: signup needs the client address behind the proxy. Earlier the same day: new §1.7 public signup and §1.8 the terms and privacy pages; §1.5: the signup, invite and verify-password limits. Earlier the same day: §1.1: one lockout budget per account; §1.3: SMTP failures name no recipient; §1.6: every revocation closes the open links. Earlier the same day: new: account email, verification, password reset and change, the mail transports, and invites that need the invitee's verified email).
**Last verified:** 2026-12-04 — method: partial, §1.7's purge bullet read against `accounts/tasks.py`, with `tests/test_job_fairness.py::test_every_periodic_task_runs_at_the_periodic_priority` passing. Earlier, 2026-12-03: partial, §1.7's startup bullet read against `accounts/signup.py`'s `insecure_cookie_refusal`, with `tests/accounts/test_signup_seams.py` passing. Earlier the same day: partial, §1.1's set-email bullet, §1.2's single-use bullet, §1.3's invite paragraph, §1.5's table and §1.7's startup bullet read against `accounts/service.py`, `accounts/tokens.py`, `accounts/limits.py`, `api/households.py` and `accounts/signup.py`, with `tests/accounts/` passing and a mutation of each rule turning a test red. Earlier the same day: partial, §1.5's limits table, §1.7 and §1.8 read against `accounts/signup.py`, `accounts/limits.py`, `accounts/tasks.py`, `legal.py`, `api/auth.py` and migration 0081, with `tests/accounts/` passing (157) and eleven mutations of the signup rules each turning a test red. Earlier the same day: partial, §1.1's login paragraph, §1.3's retry paragraph, §1.5's logs bullet and §1.6's last bullet read against `auth/service.py`, `api/auth.py` and `accounts/mail.py`, with `tests/accounts/` passing and a mutation of each rule turning a test red. Earlier the same day: full, every section read against `accounts/`, `api/auth.py`, `auth/service.py`, `households/invites.py` and migration 0080 in the working tree, with `tests/accounts/` (twelve mutations of the safety rules each turned a test red) and the full backend suite run.
**Covers:** src/library/accounts/, src/library/legal.py, migrations/versions/0080_account_email.py, migrations/versions/0081_public_signup.py

> How an account gets an email address, proves it, and uses it to sign in,
> reset a forgotten password or accept an invite; how Library sends mail; and
> what keeps tokens and addresses from leaking. The routes themselves are in
> [api.md §1.9.8](api.md).

## 1.1 An account's email

- **Columns** (migration 0080): `users.email`, stored lowercased, unique on
  `lower(email)` (`uq_users_email_lower`); `email_verified_at`; and
  `terms_version` with `terms_accepted_at`, which public signup fills.
- **Accounts made before this** have no email. They sign in by username, as
  before, and accept invites by token alone (§1.4).
- **The operator sets one** from the host:

  ```console
  library user set-email anna anna@example.com             # queues a verification mail
  library user set-email anna anna@example.com --verified  # the operator vouches for it
  ```

  A new address replaces the old one, becomes unverified, and closes the
  account's open links. On an account from signup (§1.7) that is a step
  back to pending: it signs in by email only (its username is hidden), so
  until the new address is confirmed, with the link and the signup's
  password, sign-in answers `403` "confirm your email". The nightly purge
  never deletes it, because it is in a household. Pass `--verified` to change
  such an account's address without that.
- **Signing in by email.** `POST /api/auth/login` takes a username or an
  email in its `username` field. An email is compared without case, and only
  a verified one signs anyone in (`auth.service.user_for_login`). A failed
  attempt counts against the account it names, however it was named
  (`auth.service.login_name`): the username and the email share one lockout
  budget, and so does a known device. A known trade-off: someone who knows a
  username can use up its budget, then try an address, and learn from the
  `429` that the address is that account's. A lockout already says as much
  about a username, and two budgets would double an attacker's guesses.

## 1.2 Links that prove control of the address

A verification or reset mail carries a link such as
`https://library.example.com/reset-password#token=…`. The token sits in the
fragment, which a browser never sends to a server, so it stays out of access
logs. The web app reads it and posts it to the API.

| Purpose | Lifetime | What using it does |
| --- | --- | --- |
| `verify_email` | 24 hours | Marks the address verified |
| `reset_password` | 1 hour | Sets a new password and signs the account out everywhere |

What makes a token safe (`accounts/tokens.py`):

- **Random**: 256 bits from `secrets`.
- **Stored as a digest**: `account_tokens.token_hash` is its SHA-256. The raw
  token exists only in the mail, and in the mail job's memory while it sends.
- **Single use**: one `UPDATE … WHERE used_at IS NULL AND expires_at > now()`
  uses it, so two requests with one token cannot both succeed. Using one also
  deletes the account's other open tokens of that purpose. The account's row
  is locked first, so two of its links used at once take turns: one works,
  and the other is told it does not work any more, never a deadlock's `500`.
- **Bound to the address**: a token stops working when the account's email
  changes after it was sent.
- **Compared safely**: a token is found by its digest, which the caller
  cannot steer without the token, and the stored digest is then compared
  with `hmac.compare_digest`.

## 1.3 Sending mail

`LIBRARY_MAIL_TRANSPORT` picks how (`accounts/mail.py`):

| Value | What happens |
| --- | --- |
| `disabled` (default) | Nothing is sent; a warning names the kind of mail |
| `memory` | Each message is kept in the process (the tests and the e2e stack) |
| `smtp` | Sent through `LIBRARY_MAIL_SMTP_HOST` with `smtplib`, in a thread |

`smtp` needs `LIBRARY_MAIL_SMTP_HOST`, `LIBRARY_MAIL_FROM` and
`LIBRARY_PUBLIC_BASE_URL` (the links' base), or the app refuses to start. The
other settings are in [deployment.md §1.5.3](deployment.md). The sender's
domain needs SPF and DKIM records for the provider, or mail lands in spam.

**Account mail goes through a job.** `library.accounts.send_account_email`
takes the account's id and the purpose, nothing else. The job loads the
account, mints the token, commits, and sends. So neither the token nor the
address is in the job's arguments, which the job table keeps and the worker
logs. A transient SMTP failure (a 4xx reply, a dropped connection, a
timeout) retries up to five times with backoff, each attempt with a fresh
token. Anything else fails at once, as `MailRefusedError`. Every SMTP failure
leaves the sender carrying only the SMTP exception's class and reply code,
with the original suppressed: `smtplib`'s errors quote the recipient, and a
failed job is logged with its traceback.

**Invite mail goes straight from the api.** An invite's token is shown once
and kept only as a digest, so no job could send it later. After `POST
/api/household/invites` answers, the api mails the link
(`/invite#token=…`) to the invite's address. It does not retry: the inviter
also has the link and can pass it on. With mail disabled the invite is still
made. Invites are capped before one is made (§1.5), so the inviter learns
from a `429` that no mail went, and invites cannot mail strangers in bulk.

## 1.4 Invites need the invitee's verified email

`households.invites.email_refusal` decides, when an invite is accepted:

- an account with **no email** (made before accounts had one) accepts by
  token alone;
- an account with an **unverified** email is refused until it verifies;
- an account whose verified email **differs** from the invite's is refused
  (`403`).

So a leaked invite link admits only the person it was sent to.

## 1.5 What an observer learns

- **No account enumeration.** `forgot-password` and `verify-email/resend`
  answer the same empty `202` for every well-formed address. They look the
  account up and queue the job after the response has gone (a FastAPI
  background task), so the answer's timing does not depend on whether the
  account exists. Login runs Argon2 for an unknown name too.
- **Who gets mail.** A verification mail goes only to an active account
  whose address is unverified, a reset mail only to an active account whose
  address is verified. An unverified address cannot take an account over.
- **Rate limits** (`accounts/limits.py`), per process like the login limits:

  | What | Limit | Over it |
  | --- | --- | --- |
  | Each client, on each anonymous account route | resend and forgot: 5 an hour; verify and reset: 20 in 15 minutes; signup: 10 an hour; a signup challenge: 30 in 15 minutes | `429` with `Retry-After` |
  | Mail to one address, per kind | 3 an hour | The same `202`, and no mail |
  | Invites from one household | 20 a day | `429` with `Retry-After`, and no invite |
  | Invites to one address, from all households | 3 a day | `429` with `Retry-After`, and no invite |
  | Wrong signup passwords on one verification link | 5 an hour | `429` with `Retry-After`, and the link still works afterwards |
  | Wrong current passwords on one account | 5 in 15 minutes | `429` with `Retry-After` |
  | Signups that pass their proof of work (§1.7) | 5 a day per client, 20 per email domain, 200 in all | `429` with `Retry-After: 3600` |

- **Logs** name the kind of mail and the account id, never the address or the
  token. A failure logs the error's type only, because a database error's
  text can quote the address, and a failed send raises an error that names
  no recipient (§1.3).

## 1.6 Changing and resetting a password

- **Reset** (`POST /api/auth/reset-password`): the link is checked first,
  then the new password against the policy (api.md §1.9), and only then is
  the link used, so a refused password leaves the link working. Then every
  session, API token, connected app and known device is revoked, and the
  account's login lockouts are lifted: the link proved control of the account.
- **Change** (`POST /api/auth/password`): the current password, then the
  policy. The session that asked stays signed in; every other session, every
  API token and every connected app is revoked, and the open verification
  and reset links stop working. Every known device is forgotten, the browser
  that made the change included: its next sign-in after a lockout counts as
  an unknown device's. Only a browser session can change a password: an API
  token gets `403`.
- **`library user passwd`** revokes every credential too.
- **Every revocation closes the open links.** Whatever revokes an account's
  credentials (a reset, a change, `user passwd`, `user disable`) also deletes
  its unused verification and reset links. A link minted before an account
  was disabled does not work after it is enabled again.

## 1.7 Public signup

Off by default. With `LIBRARY_SIGNUP_ENABLED` off, every signup route answers
`404`, checked before the body is read, so nothing shows the routes exist.
The settings are in [deployment.md §1.5.4](deployment.md), the routes in
[api.md §1.9.9](api.md), and the code in `accounts/signup.py`.

- **Startup refuses** to run signup when any precondition is missing, and
  names each one: mail must not be `disabled` (`memory`, for tests and e2e,
  starts with a warning that no mail leaves the host), the client's address
  must be known behind the proxy (`LIBRARY_TRUSTED_CLIENT_IP_HEADER` and
  `LIBRARY_TRUSTED_PROXY_CIDRS`, or every signup shares one daily budget),
  cookies must be `Secure` (`LIBRARY_COOKIE_SECURE`; a local test stack on
  plain HTTP sets `LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES`, which counts only
  while `LIBRARY_PUBLIC_BASE_URL` names localhost),
  `LIBRARY_ALTCHA_HMAC_SECRET` at
  least 32 characters, `LIBRARY_SIGNUP_TERMS_VERSION` set, both legal pages
  loading (§1.8), and none of the instance-wide unique constraints that the
  per-household migration replaced still in the database
  (`signup.GLOBAL_UNIQUES`): two households must be able to use the same tag
  or sender name.
- **Proof of work.** `GET /api/auth/signup/challenge` hands out an
  [ALTCHA](https://altcha.org) challenge, signed with the HMAC secret, with
  its expiry (10 minutes) signed into the salt. The form sends it back solved.
  A challenge that is unsigned, signed with another key, expired or has no
  expiry gets `400`. A solved challenge is spent once: it is stored in
  `altcha_used_challenges` until it expires, and a replay gets `400`.
- **Daily limits.** Each signup that passes its proof of work is counted in
  `signup_attempts`: an HMAC of the client's address (never the address) and
  the email's domain. Over a limit the answer is `429`, and the challenge
  stays spent. The counts run under an advisory lock, so two signups at once
  cannot both take the last place.
- **The answer is the same for every address.** A well-formed signup gets an
  empty `202` whatever the address. The account work runs after the response
  has gone, as for `forgot-password` (§1.5):
  - a new address gets a new account, with a hidden username
    (`signup-<hex>`), `signed_up_at` set and the email unverified, and a
    verification mail;
  - an address that already has a verified or operator-made account gets
    nothing new: its owner gets an "account exists" mail that links to the
    sign-in page and holds no token;
  - an address with a pending signup is **replaced by the newest signup**:
    the password, name and accepted terms become the new ones, and the
    earlier verification links stop working. Someone who signed up first
    with another person's address cannot keep it from them. The per-address
    mail limit (3 an hour) caps how often this can happen: past it a signup
    to that address changes nothing and sends nothing, whoever has it.
- **Verifying needs the signup's password.** The link alone is not enough
  for an account from signup: `POST /api/auth/verify-email` without the
  password, or with a wrong one, answers `403` and leaves the link working.
  Wrong passwords count toward a limit per link (5 an hour); a missing one
  does not. So whoever holds the link must also know the password chosen at
  signup, and the newest signup is the one that can finish.
- **Before verification** the account cannot sign in: the right password
  answers `403` with a "confirm your email" detail, a wrong one the usual
  `401`, so the `403` says nothing to someone without the password.
- **Verification creates exactly one household,** named "<name>'s
  household", with the account as owner. An account already in a household
  (an invite accepted meanwhile) gets none of its own.
- **The purge** runs every night (04:23, a periodic job). It deletes accounts
  from signup left unverified for 7 days, `signup_attempts` rows older than
  2 days and expired spent challenges. Accounts the operator made, and
  verified ones, are never touched. Like every periodic job it runs at
  priority 100, ahead of any household's waiting work
  ([jobs-and-notifications.md §1.2.5](jobs-and-notifications.md)).
- **Logs** give the account id when an account is created, replaced or
  verified, the counts when a daily limit refuses, and the error's type on a
  failure: never the address, the password or a token.

## 1.8 Terms and privacy pages

The operator writes the terms of use and the privacy notice as Markdown files
and sets `LIBRARY_TERMS_PATH` and `LIBRARY_PRIVACY_PATH` (`legal.py`).
`GET /api/legal/terms` and `GET /api/legal/privacy` serve them to anyone,
signed in or not, whatever the signup flag:
`{"version": "...", "markdown": "..."}`. Both carry one version,
`LIBRARY_SIGNUP_TERMS_VERSION`: a signup accepts the two together and must
send that version back, and the account records it with the time.

A file is read on every request, so an edit needs no restart. A page whose
file or version is not set, whose file is missing, empty, not UTF-8 or over
256 KiB, answers `404` and logs why (without the path's contents). Signup
cannot be turned on until both pages load.

To publish new terms, edit the files and raise the version: a signup form
still holding the old version gets `422` ("The terms have changed").
Accounts that accepted an earlier version keep their record of it.
