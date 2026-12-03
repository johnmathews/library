# Households: Ask's backend and the PDF passwords

> Purpose
>
> Records two pieces of the households work that change what one household may use of
> the operator's setup: which households run Ask on the operator's Claude subscription,
> and whose PDF passwords are tried on an upload. Both used to be the instance's and are
> now decided per household.

**Date:** 2026-12-03
**Branch:** `worktree-eng-multi-household`
**Issues:** #253

## 1. Ask on the subscription is the operator's household's alone

The subscription backend runs Ask on the operator's own Claude login. Anthropic's terms do
not let that login serve other people, so a household other than the operator's must not
reach it. Migration 0058 adds `households.allow_subscription`, true for household 1 only,
and `resolve_backend` sends every other household to the API key. The operator can allow
another household from the host (`library household subscription`).

Three things came out of review:

- **An empty API key is no key.** Compose passes an unset variable as an empty string, so
  the key read as set and Ask failed with a 500 instead of the 503 that says what to do.
  The setting now turns a blank key into none.
- **The operator's view is the instance's.** The admin route answers for the instance
  whatever household the operator works in. The household's own route answers for its
  household.
- **The host's setup is the operator's to see.** The credential status and the instance's
  backend are null for everyone but the operator, so a household that signs up never reads
  how the operator's host logs in.

## 2. Each household's PDF passwords

Ingest used to try one instance-wide list of passwords on every encrypted PDF, so one
household's password opened another household's upload. Now each household keeps its own
list (migration 0059, `household_pdf_passwords`, under row-level security). Only the
household the document is filed into has its passwords tried.

- **Stored encrypted.** Each password is encrypted with a new key, `LIBRARY_SECRET_KEY`
  (Fernet), so a database dump alone does not give them away. A key that is malformed stops
  the start. A password the key cannot read is logged and skipped, never an error in ingest.
  Rotating the key means setting the lists again; docs/deployment.md §1.7.6 says how.
- **Write-only.** A household admin replaces the whole list and reads back only how many
  there are. No route returns a password. Export leaves them out. Reset keeps them, as set-up
  rather than content. Erasure deletes them.
- **The old list for one release.** `LIBRARY_PDF_UNLOCK_PASSWORDS` is still tried for household
  1 alone, after its own list. `library household import-pdf-passwords --household 1` moves it,
  and then the variable can go.
- **The sweep.** `library sweep-encrypted` tries each failed document with its own household's
  passwords.

The test that proves the point uploads the same kind of locked PDF into two households: the
one whose admin stored the password gets it unlocked; the other gets it stored still locked.
Before the change, the second upload was unlocked too.

### 2.1 Where a password could still leak out

Review found two places a secret left the app despite "no route returns a password":

- **The 422.** FastAPI's validation error repeats each failing `input`, so a list of 51
  passwords came back whole. The PDF-passwords route now answers its 422 without `input`, via
  one `RequestValidationError` handler in `app.py` that applies to the routes named in
  `households.INPUT_HIDDEN_ON_422` and leaves every other route's 422 as it was. The narrow
  scope is deliberate: other clients may read `input`, and no other body here is a secret.
- **The boot log.** pydantic's start-up error prints the value it refused, so a key one
  character off the real one went to the container log. `Settings` now sets
  `hide_input_in_errors`, for every setting, since several of them are secrets.

Two admins saving at once also collided on `(household_id, position)` and got a 500. The save
now takes a per-household advisory lock, so the second waits and then wins.
