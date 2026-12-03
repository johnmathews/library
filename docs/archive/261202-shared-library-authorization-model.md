# Shared library authorization model

**Status:** superseded by [../adr/0001-open-signup-multi-household.md](../adr/0001-open-signup-multi-household.md) (2026-12-02).

This is `docs/architecture.md` §1.5.1 ("Authorization model — shared library, no
per-user ownership") as it stood on 2026-12-02, copied verbatim below. It
describes the single-household deployment. Section references such as §1.5 point
into `architecture.md` as it was then.

This is a **deliberate design decision**, stated here so it is not mistaken for
a gap: **the corpus itself has no per-user resource ownership.** Authentication
is the only gate on it, and beyond the admin/non-admin split every authenticated
user has full read **and write** access to the *entire* library.

- The API router applies `current_user` + CSRF globally (`src/library/app.py`),
  so anonymous requests are rejected (`401`). But no *corpus* endpoint checks the
  caller against a resource's creator. Any signed-in user can view, edit, and
  delete **any** document, its metadata, notes, **comments**, tags, projects,
  matters and projects — not only the ones they created.
- `documents.uploader_id` and `document_comments.author_id` are **provenance /
  attribution** ("who added this"), surfaced for context. They are **not**
  authorization boundaries and are never enforced on read or mutation.
- **Two exceptions, both per-user by design and genuinely enforced:**
  **Ask conversations** (`ask_threads`) and **saved views** (`saved_views`).
  Each is scoped to `user_id` and another user's row 404s rather than loading —
  `src/library/api/ask.py` (`thread.user_id != user.id`) and
  `src/library/api/saved_views.py` (`_get_owned_view_or_404`). These are
  personal working state, not shared corpus, which is why they are scoped.
- The only elevated boundary is **admin** (`users.is_admin`), which gates global
  taxonomy/project mutations, user management, and the `/admin` surface.

**Why:** the deployment is a single household — named family accounts sharing
one library (§1.5). The whole point is a shared, fully visible and collaboratively
editable corpus (e.g. two family members annotating the same document), not
per-user silos. Per-user ACLs would work against that.

**For reviewers and automated tooling:** a finding that assumes per-user
ownership — e.g. "IDOR: user A can edit user B's comment" — describes the
*intended* model in this deployment, not a vulnerability. This decision would
need revisiting **only** if the app is ever opened beyond a single trusted
household; at that point per-resource authorization would have to be added
across documents, notes, comments, and taxonomy alike.
