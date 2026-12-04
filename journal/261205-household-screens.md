# Household and signup screens

Lane screens of the household follow-ups run: W10 (the signup page fixes from
#266 and an e2e flake from #270) and W9 (the household and admin screen gaps
from #267). The API already had everything these screens needed, except the
jobs list's filter.

## What changed

- **Validation errors read as sentences.** A `422` from request validation
  carries a list (`[{loc, msg}]`). `readError` in `api/client.ts` now turns it
  into a sentence per item and keeps the list on `ApiError.body`. Forgot
  password, reset and resend no longer show raw JSON, and the Email-in panel
  reads the list from the body instead of sniffing the string for `[`.
- **Signup.** The ALTCHA widget fetches its challenge through the page
  (`customfetch`), so a `429` says how long to wait. A `422` lands on its
  field: by `loc` for a validation list, by exact match against the route's
  four fixed sentences (`SIGNUP_REFUSALS`), else on the password field, the
  route's only other `422`. The regex guesses are gone.
- **Verify email** marks a signed-in person confirmed only when
  `GET /api/auth/me` says their own address is: the answer does not say whose
  address a link confirmed.
- **axe** now audits `/verify-email`'s password step.
- **The share-sheet e2e** taps Download only after the preview paints page 1.
- **Household page:** a Storage tab (member and above) and a PDF passwords
  tab (admin and above). **Admin:** a Storage tab with each household's limits.
- **Admin → Users** offers a household picker: this household, any other by
  name, or a new one.
- **Role hiding.** The Vocabulary page shows each role only what it may do.
  Upload and New note are hidden from a viewer, and their routes send a viewer
  to the dashboard.
- **Email-in.** When the stored token cannot be read with the current
  `LIBRARY_SECRET_KEY`, the server logs the household and the remedy, and the
  tab says *No address yet* instead of showing an empty box. An admin gets a
  new address in one step.
- **Jobs list.** A household's finished export and erasure stay in the default
  view; the periodic tasks' successes are still hidden (decision D4).

## Decisions

- **Exact sentences, guarded by a test that reads the server.** A string
  `422` from signup names no field, and naming one would change a response
  body in another lane's file. The table matches the server's wording
  exactly, and `api/__tests__/account.spec.ts` reads
  `src/library/api/auth.py` and fails if a sentence or a body field drifts. A
  server-named field remains the better fix, for a later run.
- **The jobs filter names the two tasks by their task objects**
  (`export_household.name`, `erase_household.name`), so the names cannot
  drift from the tasks.
- **PDF passwords are sent as typed.** Blank fields are dropped, but a
  password is not trimmed: a space can be part of a real PDF password.
- **Viewers and the document page.** The document page's editors still show
  to a viewer, and the server refuses the write. The user accepted leaving
  them for the public-demo run, which hides them. The roadmap keeps one
  bullet for it.
- **An operator in no household** is not offered "this household" on the
  create-user form, since the server has nothing to default to and answers
  `422`.

## Verification

- Every behaviour change has a unit or e2e test that was seen failing before
  the change, or, for the axe audit and the drift guard, seen failing when the
  behaviour was broken by hand.
- `pdf-preview.spec.ts` passed 20 runs of 20 on mobile-webkit
  (`--repeat-each 10`, no retries). The flake's cause was inferred, not
  reproduced.
- The changed e2e specs ran on chromium with axe; `role-controls.spec.ts`
  also ran on mobile-webkit and tablet-webkit.
- The full suite runs once, on the combined tree of the three lanes, before
  the run's single pull request.
