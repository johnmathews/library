# Search, households and polish: how the run went

The coordinator's entry for the run tracked in #276. Three lanes (search,
households, polish) built ten units in parallel; each lane has its own entry
(`261205-search-quality.md`, `261205-households-finish.md`,
`261205-frontend-polish.md`). This one records what only the combined branch
and the deploy could show.

## 1. Outcome

- #279 merged the three lanes as one squash and deployed on the same day.
  Every `ci.yml` job ran locally on the combined tree first, so GitHub ran CI
  twice in all: once on the PR, once on `main`.
- Production `eval-recall` after the deploy, run twice with the same result:
  buried-clause 0.33 → 0.67, breadth 0.17, every other case 1.00, mean
  0.786 → 0.833. `recall-baseline.json` is re-recorded from that run, against
  464 archive documents (the old one said 266).
- Follow-ups: #277 (full-text ranking without inverse document frequency),
  #278 (the breadth case may measure its own crowders), #280 (money amounts are
  described as magnitudes but nothing enforces it).

## 2. Decisions

1. **No context-header change.** The September diagnosis of #105 blamed the
   `sender · date · kind · title` header. Four header variants, measured on the
   deployed host, all lowered the mean, so the header stays and nothing is
   re-embedded.
2. **Question words are dropped in the full-text half of `semantic_search`
   only.** The web UI's keyword search keeps every word, ANDed.
3. **A viewer gets no Edit mode at all**, layout editing included; splitting
   the two is a design change of its own.
4. **Signup may open without terms or a privacy notice**, the owner's decision
   at the plan gate. Legal settings are all or none: some but not all refuses.

## 3. What the integration branch caught

- **A doc no lane owned was wrong.** After #163, a document found only by
  full-text search carries passages, but `docs/mcp.md` and the
  `semantic_search` tool's field description, which MCP clients' models read,
  still said an empty `passages` list meant "only the keyword ranking found
  it". The search lane had read `docs/mcp.md` and judged it accurate. It was
  fixed on the integration branch. Lesson: when a unit changes what a field
  means, grep every description of that field, including the strings a tool
  sends to clients, not only the docs in the unit's footprint.
- **The journal index merged clean and wrong**, as it has before: regenerate it
  after every merge, without waiting for the check to fail.
- **Docs stamps after a squash.** Only a doc stamped before the squash's date
  minus the one-day grace, and covering a changed file, goes red. Here that was
  `docs/mcp.md` alone. Docs whose covered code changed one day after their
  stamp do not go red later, because the check compares commit dates, not
  today's date.

## 4. Gotchas

- `pip-audit`'s ignore list in `ci.yml` is a folded YAML block (`>-`). Reading
  it with `grep` and `sed` gives `>-`, not the advisory ids; parse the YAML, or
  the local audit shows advisories CI ignores.
- The e2e and compose-smoke stacks both publish `:8000`; run them one after
  the other, each under its own compose project name, and remove the `.env`
  compose-smoke writes before an e2e run.
