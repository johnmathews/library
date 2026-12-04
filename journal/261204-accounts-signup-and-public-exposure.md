# Accounts, public signup and public exposure

> Purpose
>
> Records the signup lane of the households work: an email address on every account,
> public signup behind a flag, and what the instance shows the open internet once
> strangers can reach it. It also records why the lane reached main as one commit.

**Date:** 2026-12-04
**Branch:** `eng-multi-household-signup`
**Issues:** #253

## 1. An email on every account

Before households, every account was made by the operator, who also reset passwords by
hand. A stranger who signs up needs a way back in without the operator, so each account
now has an email (migration 0080), verified by a single-use link. Forgot-password and
reset work by mailed links, and signed-in users can change their password. Tokens are kept
only as digests and expire. A reset or a change revokes every other session, API token
and connected app. The forgot and resend routes answer the same for every well-formed
address, so they never say whether an account exists. The username and the email share one
login lockout, so signing in by either name does not double the attempts.

Invites are mailed now. Accepting one needs the invitee's verified email. Invites have daily caps, per household
and per invited address, checked before an invite is made.

## 2. Public signup, off by default

`LIBRARY_SIGNUP_ENABLED` turns it on, and startup refuses to run it while anything it
depends on is missing: mail, the client's real address behind the proxy, Secure cookies,
the ALTCHA secret, the legal pages, and the per-household unique constraints. Each
refusal names its setting. A signup must solve an ALTCHA proof of work, and each solved
challenge is spent once. Daily limits per client address and per email domain are counted
under an advisory lock. Each limit stores only an HMAC of the address, never the address.
Every well-formed signup gets the same empty `202`, and the account work runs after the
response has gone.

The Secure-cookie rule needed an escape hatch for local test stacks on plain HTTP.
`LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES` lifts it, but only while `LIBRARY_PUBLIC_BASE_URL`
names localhost or a loopback address. A lookalike such as `localhost.example.com` or a
`127.0.0.1.nip.io` name does not count, so the flag cannot ship to production by mistake.

## 3. What the open internet sees

Signup makes the instance public, so the lane closed what a public visitor could learn:

- **API docs.** `/openapi.json`, `/docs` and `/redoc` are the operator's. Signed out they
  answer `404`, the same as a path that does not exist. Swagger's OAuth redirect page is
  gone: the API declares no OAuth2 scheme for it.
- **`/metrics`** takes a bearer token when `LIBRARY_METRICS_TOKEN` is set. A blank value
  counts as unset. Before that fix, a bare `Bearer` header matched an empty token.
- **`/healthz`** sends its `*_detail` fields only to a caller on this machine. That means
  a loopback peer that sends no forwarding header. A proxy on the same host forwards for
  someone else, so it does not count. `deploy.sh` and the container healthcheck read
  only `status`, `git_sha` and `ocr_models`, so they lose nothing.
- **Headers** on every response: `nosniff`, a same-origin referrer, `X-Frame-Options:
  DENY`, a `Permissions-Policy`, and HSTS only when cookies are Secure.
- **A Content-Security-Policy** with `script-src 'self'` and a hash of the SPA's inline
  seed script, computed from the built `index.html` at startup. It ships Report-Only, and
  `LIBRARY_CSP_ENFORCE` enforces it once the live site shows no reports. `frame-ancestors`
  is ignored in Report-Only, which is why `X-Frame-Options` stays.

The policy lives in `security_headers.py`. observability.md §8.1 quotes it, and a test
keeps the two equal. compose-smoke checks the header against the image's own
`index.html`.

Two libraries inject fixed `<style>` elements, and their hashes are pinned in
`style-src`: the ALTCHA widget's, and VueUse's `useDark`, which disables transitions for
one frame on each theme change. The unit tests did not find the second one. A real
browser under the enforced policy found it on the first load. An upgrade of either
package can change its hash, and the frontend's CSP spec is the guard.

An unhandled `500` carries none of these headers. Starlette's error middleware sits
outside every middleware the app adds, and a plain-text error page has nothing to frame
or sniff.

## 4. One commit onto main

After the backend's first PR merged, its branch was rebased onto main. This lane's base,
the old tip of that branch, stopped being an ancestor of anything on main. Replaying the
lane's eight commits one by one would have repeated the same conflicts in the doc stamps
eight times. The lane was squashed and replayed with `git rebase --onto origin/main
<old base>`, which hit nine conflicts, all at the seams: an import line, the dependency
list, the route counts and doc stamps. The route counts were recomputed from the merged
policy, never by merging the two numbers. Migration 0080 now follows main's 0060.
