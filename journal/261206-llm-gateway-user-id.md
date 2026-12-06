# A user id on every API call, for the LLM gateway

The home server is getting one LLM gateway on the infra VM that every app's
Anthropic calls go through. It counts usage per app and per person, and it
learns the person from the Messages API's own `metadata.user_id` (work unit
W9 of the gateway's engineering-team run in the home-server repo). This entry
is library's half: it sends that id. Nothing else about a call changes.

## What changed

- `llm/metering.py` is already the one place a call is made, so the id is
  added there. `Meter` has a new field, `llm_user`, and
  `MeteredMessages._call` sends it as `metadata={"user_id": ...}` when it is
  set (and the caller passed no `metadata` of its own). `llm_user_id(user_id,
  is_demo=...)` turns a user into the value: the database id as a string, or
  `demo` for a public-demo account.
- The call sites (docs/llm-backends.md §9.7):
  - Ask and its thread title: the asking user (title calls inherit the meter
    through `for_surface`).
  - Chart drafting: `POST /api/spending/draft` now takes the user and passes
    `llm_user` to `draft_rule`.
  - A document's extraction, repair, markdown and matter filing: the
    document's `uploader_id`, which is on the loaded row at each site, so no
    extra query. A mail-in document has none and sends no id.
  - Facet labelling and amount backfill have only a document id, and email
    labelling and the `eval` commands have no person: they send nothing. The
    gateway counts those as `none`.

## Decisions

- **A separate field, not the ledger's `user_id`.** `llm_spend.user_id` means
  "the person who asked" (§9.1) and is null for background stages. Writing
  the uploader there would change what the ledger and the usage screens
  report, so the gateway's id has its own field and the ledger is unchanged.
  Chart drafts keep a null ledger user too, as before.
- **A database id, not a name or email.** Anthropic asks for no personal
  information in `metadata.user_id`, and the gateway maps ids to labels from
  its own config.
- **The subscription path is untouched.** It runs the Claude Code CLI through
  the Agent SDK and does not reach the gateway.

## Tests

Written first and seen failing (`AttributeError` on `llm_user`, `KeyError:
'metadata'` on the faked clients):

- `tests/test_llm_metering.py`: on the wire through `httpx.MockTransport`, a
  person's call and its title call carry `{"user_id": "42"}`, a demo
  account's carries `demo`, a call with no person carries no `metadata`.
- `tests/test_api_ask.py`: an Ask turn sends the signed-in user's id on every
  tool-loop call; a minted demo account sends `demo`.
- `tests/test_api_spending.py`: a chart draft sends the asker's id.
- `tests/test_extraction_apply.py`: extraction is sent as the uploader, and a
  document nobody uploaded sends no id.
