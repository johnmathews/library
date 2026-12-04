# Per-household storage quotas

> Purpose
>
> Records how each household's storage is limited: what counts, where a new file is refused, and
> how mail that does not fit is held rather than lost.

**Date:** 2026-12-04
**Branch:** `worktree-eng-multi-household` (plan unit W30)
**Issues:** #253

## 1. The problem

With public signup, one household could fill the server's disk. W29 limits how often an account
files something, not how much a household keeps.

## 2. Decisions

1. **Bytes and documents, per household.** `documents.size_bytes` is the stored original's size,
   set when it is filed. The quota is two settings, with an operator override per household, and
   `0` is no limit, as in W29. The operator chose the defaults on 2026-12-04: 5 GB and 10,000 documents
   per household.
2. **The trash counts.** Its files stay on disk until they are deleted for good or purged after 30
   days. Not counting them would let a household upload, delete and upload again without limit.
   The refusal says so, and says how to make room.
3. **Exports do not count** (the W23 amendment's recommendation): a household at its limit must
   still be able to export its data to leave. They are not document rows, so nothing extra was
   needed.
4. **Checked before `store()`, after the duplicate check.** A duplicate stores nothing and is never
   refused. Two uploads at once can both pass and go over by one file each; a lock would cost
   every upload for an overshoot of one file.
5. **Notes count too, and their bodies now have a size limit.** A note writes a file like an upload
   does, and its body had no limit at all. Folded in at the coordinator's request: a body over
   `LIBRARY_MAX_UPLOAD_BYTES` is `413`, and a create or a growing edit past the quota is the same
   `403` as an upload. A shrinking edit always goes through.
6. **`403` with a `code`.** Like the AI budget's `429`, the code lets the frontend show its own
   message. Not `413`, which the upload form already reads as "this file is too large", and not a
   `5xx`, which the server's error-rate alerts would count.
7. **Mail is held, never dropped.** The poll checks before the label pass, so a message that cannot
   be filed costs no model call, and holds it as `quota_exceeded`, even with holding switched off:
   the alternative files the message to Processed with nothing in it. If the household's storage
   cannot be read, the poll reads the message as usual and `ingest_file` weighs each file again.
8. **Household 1 starts without limits** (migration 0063), as 0058 kept the subscription there,
   so the operator's own archive is never refused by a default chosen for strangers.

## 3. Verification

- Twenty tests in `tests/test_storage_quota.py`: the byte and document limits at exactly the
  limit and one past it, the trash until it is deleted for good, no limit, notes (create, grow,
  shrink, the body limit in UTF-8 bytes), MCP, the email hold both through `poll_mailbox` and the
  real async poll in a second household, the three routes, and the backfill (including a missing
  file). The 0063 round trip and its guard in `tests/test_migrations.py`.
- Eighteen mutations each turned a test red, among them both off-by-ones, the trash excluded, the
  override ignored, the email check unwired or read in the wrong household, and the `403` turned
  into a crash.

## 4. Left open

- The frontend shows the refusal's `detail` as it stands; a storage page and a banner keyed on
  `household_storage_full` are frontend work.
