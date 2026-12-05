# Households finish: role-hidden writes, optional terms, stale comments

Lane households of the search-and-households polish run: W4 (#267), W10
(#266, the code side) and W5 (#271), one commit each, on one branch that the
coordinator merges with the other lanes.

## What changed

- **The document page hides writes by role (#267).** A viewer opens, previews,
  downloads and asks about a document, and sees no control that would change
  it. The edit toggle, metadata editors, facet selects, note editing and
  restore, comments' add, edit and delete, the payment split, delete, restore
  and Verify & next all go. A short note in the Actions card says who can
  change the document. "Delete permanently" needs a household admin, on the
  document page and in Recently deleted. A viewer who opens
  `/documents/:id/delete` is sent back (`meta.writerOnly`).
- **Signup may open without terms (#266).** The owner decided on 2026-12-05
  that signup may open without terms or a privacy notice. The three legal
  settings are now optional together. With none set, the config's terms
  fields are `null`, the form has no terms box and the account records no
  version. With all three set, nothing changes. With only some set, startup
  still refuses and names what is missing, so a half-finished setup cannot
  open signup without the terms the operator meant to have. The decision is
  quoted in roadmap §1.1, accounts.md §1.8 and an amendment to ADR 0001.
  Switching signup on in production is still the owner's host-side work.
- **Stale comments and plan-unit ids (#271).** Comments now match the code
  they sit on: a part-way Ask turn that hits the cap is saved, mail is routed
  by plus-address, and a reset deletes only from the household's own root.
  Every `Wn` in `src/library` and `frontend/src` now says what the unit did.
  `tests/test_no_plan_unit_ids.py` keeps them out, with an empty allowlist.
  `metering.instance_spend` is deleted, and deployment.md §1.5.6 says the
  isolation probe needs the HTTPS origin.

## Decisions

- **Each component reads the auth store itself; no `canEdit` prop.**
  `FacetEditor` also mounts in the spending drill, outside this lane's files.
  A prop would have left that mount ungated. The cost is a Pinia and a
  signed-in member in every component spec (the `signInAs` helper).
- **Defence in depth on edit mode.** The shared edit-mode flag is a module
  singleton. The view and the metadata editor read it as `flag && canWrite`,
  and a watcher clears it when the role drops, so a viewer never sees an
  editor even with the flag left on from another session.
- **"Terms apply" means any of the three settings is set.** Keying on the
  version alone would have let a set path with no version open signup
  without terms. Keying on all three would have made a half-set
  configuration look like "no terms".
- **The 135k-token figure was dropped, not replaced.** Production's
  per-call metric (`library_ask_input_tokens_per_call`) had only a handful of
  subscription turns in 30 days, too few to print as a number in the UI. The
  copy now says the subscription spends more per turn, and why.
- **ADR 0002 gets one dated line.** The ADR is a point-in-time record, but
  its bullet promised a later removal, so a line now says #271 did it.

## Surprises (all accepted by the coordinator)

- `docs/facets.md` and `docs/api.md` describe code these units change.
  Both joined the units' files and were re-stamped.
- `docs/admin.md` covers files W5 touched only in comments. It was
  re-stamped so docs-stamps does not go red if the squash lands on a later
  day. `docs/mcp.md` has the same exposure and is re-stamped once on the
  integration branch, because another lane also needs it.
- Four docs stamped 2026-12-04 cover code already changed on main that day.
  By the one-day grace rule they go red on 2026-12-07 whatever this run
  does. The coordinator re-stamps them on the integration branch.

## Gotcha

- A red proof done with `git checkout -- <file>` reverts **every uncommitted
  edit in that file**, not just the line under test. Planting an id in a
  file W5 had already edited, then checking it out, silently undid the real
  edit. The guard caught it at once by going red on the old ids. Plant the
  probe in a file with no pending edits, or remove it by hand.
- zsh does not split `$VAR` into words, so `pytest $FILES` passes one
  argument and runs nothing ("no tests ran"). Use an array: `"${FILES[@]}"`.
