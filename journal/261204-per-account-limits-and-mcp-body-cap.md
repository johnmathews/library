# Per-account limits and the MCP body cap

> Purpose
>
> Records the limits that stop one signed-up account from making the server do unbounded work:
> counts per user and per household on the routes that cost work, and a cap on the size of an
> MCP request body.

**Date:** 2026-12-04
**Branch:** `worktree-eng-multi-household` (plan unit W29)
**Issues:** #253

## 1. The problem

With public signup, anyone can hold an account. Before this, nothing counted how often one
account uploaded, asked a question or made a household, and the household AI cap limits money,
not requests. An MCP request body had no size limit at all, so a caller could stream any amount
into the JSON parser.

## 2. Decisions

1. **One counter module, settings for the numbers.** `library.auth.usage_limits` counts four
   actions in the existing in-process sliding-window limiter: uploads and notes, AI requests (Ask
   and the chart draft), new households, and invite links (preview and accept). Uploads and notes
   share a bucket, and so do Ask and the draft, so a caller cannot dodge a limit by switching
   routes. Each number is a setting and `0` turns it off (`docs/api.md` §1.2.1). The operator
   accepted the proposed defaults on 2026-12-04: 300 and 600 an hour for uploads and notes, 60
   and 150 for AI requests, 5 new households a day and 30 invite links an hour per user.
2. **Per user and per household.** The household count stops several accounts in one household
   from multiplying the per-user limit. New households and invite links count per user only.
3. **A route dependency, not middleware.** The dependency sees the signed-in user and the
   household the request works in, which a path-matching middleware would have to work out again.
   A refused request is not counted, so waiting out `Retry-After` always works.
4. **MCP shares the web's buckets.** `ingest_document` and `create_note` count in the same buckets
   as web uploads and notes, so the limit holds whichever way a file comes in.
5. **The body cap counts; it never buffers.** `McpBodyCap` refuses a declared `Content-Length` over
   `ceil(max_upload_bytes * 4/3) + 1 MiB` before reading anything, and counts a body without one as
   it arrives. Reading the whole body first would have been simpler, but it would let a caller
   with no token make the api hold about 134 MiB per request, where today the bearer check refuses
   such a request unread. Over the cap, the app is told the client went away, whatever it answers
   is dropped, and the caller gets the `413`.
6. **A savepoint for the backlog count** (W28's gate note N1). When `defer_in_household` counts the
   backlog on a caller's session, a failed count now rolls back only itself, so the caller's
   transaction stays usable.

## 3. Verification

- Body cap: at the cap the request goes through and one byte more is a `413`, both with a declared
  length and chunked, through the real app with a valid token, and on the wrapper alone with a
  body in many chunks. A lying `Content-Length` is still counted.
- Limits: each route and the two MCP tools are refused past their count; a second member of the
  household is not refused by the first member's per-user count, but is by the household count.
- Eleven mutations (both off-by-ones, no declared check, no counting, floor for ceil, the app's
  answer not dropped, a refused request counted, the per-user key by household, and three
  unwired routes or tools) each turned a test red.

## 4. Left open

- The counters live in the one api process, as the login limits do. More api processes would
  multiply every limit.
