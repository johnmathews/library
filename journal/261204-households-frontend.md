# Households, the web app

> Purpose
>
> Records the frontend lane of the households work: the pages a person uses to
> run their households and their own account, how a stale tab is kept from
> writing into the wrong household, and what the end-to-end stack had to learn
> to test signup for real.

**Date:** 2026-12-04
**Branch:** `eng-multi-household-frontend`

## 1. Households in the app

A person can belong to several households, so the user menu gained a switcher,
and a session with no household chosen lands on a page that asks. Switching
loads a fresh page rather than patching stores in place: an answer from the old
household arriving after the switch must never be shown, and a full load is the
one way to be sure nothing kept the old household's data.

The household got a page of its own, `/household`, with tabs that appear by
role: Members, Invites, Email-in, AI usage, Email triage, Taxonomy, and Export
and delete. Settings became personal only, and Admin the operator's alone. An
empty household's dashboard shows ways to start (upload, forward mail, invite
someone) instead of an empty list.

## 2. A tab that still shows another household

Reads were already guarded: an answer is checked against the household that
asked. Writes needed the server's help. Every write names the household the
page shows (`X-Library-Expected-Household`), and the server refuses one that
no longer matches with `409 household_changed`. The page then reloads into the
household the session is really in. The end-to-end spec types a note, moves
the session behind the page's back, and checks that Save is refused and the
note is in neither household. It waited, skipped, until the backend refusal
reached main, and runs now.

## 3. A person's own account

Signup, confirming an address, resetting a password, and Settings → Account
(change the password, delete the account) follow the account-pages mockup. The
signup check is the ALTCHA widget, the version that solves the server's
challenge, solved in the browser.

## 4. Testing signup for real

The end-to-end stack now runs signup the way a local test stack may: a Mailpit
sink takes the mail and the specs read the links from its API. Three things
surfaced only there.

- **The worker sends the mail.** Mail settings on the api alone meant every
  verification job ran and reported that mail was off. The api and the worker
  now share one block of settings.
- **Signup counts each client.** Its limit is ten an hour per client, and every
  test reached the api from the same peer, so two runs in an hour failed. Each
  test now sends its own client address, which the test stack trusts, the same
  way the limit tells people apart in production.
- **A long name hid the page title.** New people have long generated names. On
  a phone, the user menu's name took the whole app bar and squeezed the page's
  `<h1>` to zero width. The name is now capped. This predated the lane; the
  seeded test user is called "E2E", which is why nothing noticed before.

The accessibility audit now covers the six signed-out pages. On `/signup` it
found that the widget's logo is a link inside an `aria-hidden` wrapper, so the
logo is now hidden. A new spec loads the app from the api itself, the only
origin that sends the Content-Security-Policy, and requires no refusal,
including the signup check's `blob:` worker and the PDF preview's worker. It
first proves it can see a refusal at all.

## 5. Kept for later

- A sign-out the server refuses has no test yet.
- An invite token left over from an abandoned invite should be cleared by any
  other sign-in.
- The invite page could read its token once and forget it.
