# Household follow-ups: three lanes, one pull request

The households run left seven follow-up issues (#266-#271, #166). This run
closed the ones that did not wait on switching public signup on, in three
parallel lanes, each on its own branch and worktree, each unit reviewed
against its acceptance criteria before the next started. The lane entries
hold the detail:

- [Isolation hardening](261205-isolation-hardening.md): W1-W3 (#268, part of
  #267).
- [Reliability](261205-reliability.md): W4-W8 (#269, #270, #166, part of #267).
- [Household and signup screens](261205-household-screens.md): W9-W10 (#267,
  #266's page fixes, part of #270).

## How it shipped

The lanes tested narrowly (their own files, plus the isolation suite where
they touched tenancy) and opened no pull requests of their own. Their
branches were merged into one integration branch, the whole CI job set ran
once locally on that tree, and one pull request went up. That costs one CI
run instead of three, and it catches what three separate branches cannot: a
seam two lanes share.

Two such seams were found before the merge, not after:

- **Two migration heads.** Both lanes' first migrations revised 0082. Each
  branch upgraded fine alone; merged, `alembic upgrade head` would have
  refused. Disjoint files, so git showed no conflict. The integration merge
  re-points 0090 onto 0083 and checks `alembic heads` for one.
- **The journal index** merged without a conflict and was still wrong: it is
  regenerated after every merge, not trusted.

## Decisions made during the run

- **Preferences are per person**, so they work with no household (W3).
- **The AI spend day and the cap's month follow Amsterdam time** for the whole
  instance. The cap's month was a later question: the day alone would have
  left the two on different clocks, and one caller (the budget backfill) was
  found still computing its own UTC month. It now reads the one definition in
  `metering.month_start`.
- **Finished exports and erasures stay in the jobs list**; periodic tasks
  stay hidden.
- **A viewer still sees the document page's editors.** Every entry point and
  every household page hides what a role cannot use; the document page is
  left for the public demo household, which is the first place viewers exist.

## Left outside the repository

- **The webserver's environment.** W1 stops the api using the system role,
  but the host's deployment still hands the webserver that role's URL and
  password. The change belongs to the configuration management, and its order
  matters: the new image first, then the configuration. The image before W1
  refuses to start without the URL, so the other order takes the webserver
  down. The order is in [deployment.md](../docs/deployment.md) §1.1.1.
- **A collation refresh on the production database** (#269): the two
  template databases recorded a newer collation version than the server's.
  Refreshed with approval, after checking neither held an index of its own.
