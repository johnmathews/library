# A household's own kinds, two button states, and filing letters

One PR for four issues: extraction never assigned a kind a household had added
(#307), a design token's usage text disagreed with the brand doc (#308), the
button component did not match its design-system card (#309), and the review
rules flagged a tax filing schedule for a missing amount (#311). This entry
records the decisions, what the checks found, and what was left alone.

## 1. Decisions

- **Extraction reads the household's kinds (#307).** The kinds a document can
  get were a fixed list in code, so a household's own kind was never offered to
  the model and a kind it had deleted still was. `library.extraction.kinds`
  now loads the household's rows for each extraction and builds an output
  schema whose `kind_slug` accepts exactly those slugs. A household with the
  built-in kinds and no hints gets the same prompt and schema as before, byte
  for byte, so nothing changes for it and the recorded golden answers stay
  valid.
- **A kind carries an optional hint.** John chose this at the plan gate. A
  slug and a name are often not enough for a model to tell a household's kind
  from a built-in one, so a kind has up to 300 characters saying what belongs
  under it. The Kinds card shows the hint under the name (mockup
  `261212-kind-hint`, option A).
- **Household text is flattened before it reaches the prompt.** A name or a
  hint becomes one bounded line, so it cannot start a new line and read as
  another rule.
- **At most 50 own kinds are offered, the oldest first.** Each own kind adds a
  line to every prompt and nothing else limits how many a household adds.
  Oldest first keeps the prompt stable when another kind is added past the cap.
- **Two button states (#309).** John chose the design-system card's version
  (mockup `261212-unavailable-button`, option A). `disabled` now means
  unavailable: faded to 40%, `aria-disabled`, still focusable. `busy` means
  working: full colour, `aria-busy`, and a label that says what is happening.
  The component no longer sets the native `disabled` attribute, and ignores a
  click in either state itself. About 65 call sites moved, and views with
  several actions gained a small "which action is running" value so only that
  button shows as working.
- **A filing letter is exempt from `missing_amount` (#311).** A tax letter
  that sets filing and payment dates prints no amount, so there is nothing to
  have missed. The exemption needs kind `tax`, no printed amount in the text,
  and either the letter's title word or three or more filing-period mentions.

## 2. What the checks found

1. **The golden-corpus tier would have failed in CI** (confirmed). The replay
   and the recorder both swap `extractor._attempt` for a wrapper with the old
   signature, and `extract` now passes two more arguments. The tier needs the
   corpus, which a fresh worktree does not have, so two local suite runs
   skipped it and stayed green. An independent review of the diff caught it.
   Both wrappers now pass the rest of the request through, the recorder shares
   one wrapper with the tests, and `tests/test_golden_cassette.py` calls both
   with every keyword argument `_attempt` declares, with no corpus needed.
   With the corpus copied into the worktree the tier passes.
2. **A link-style button still navigated when unavailable** (confirmed). Once
   the component stopped using `pointer-events-none`, the router link's own
   click handler ran first. A capture-phase handler now blocks it, proven with
   a real router in the unit test.
3. **A hint typed for a name that already exists was dropped without a word**
   (confirmed). `POST /api/kinds` returns the existing kind and keeps its
   hint, and the form cleared as if it had saved. The form now says the hint
   was not saved and keeps what was typed.
4. **The filing-letter exemption could hide a real miss** (confirmed by test).
   It looked for a currency sign beside a digit, and OCR often drops the euro
   sign. A figure written as money with no sign now counts as a printed
   amount, and so does a currency code run into the figure.
5. **The local e2e run failed on the signed-out legal pages** (confirmed, not
   this change). The development stack has no legal-text mount. A separate
   stack built the way CI builds it, with the e2e compose overlay, passed.

One real-model run on the local stack, with an invented payslip and a
household kind "Payslip" that carries a hint: the model was offered the
household's own kinds and assigned `payslip`. One document shows the path
works end to end. It does not show how often a model prefers a household's
kind over a built-in one.

## 3. What is deliberately not done

- **Review rules still know only the built-in kinds.** A household's own kind
  is never a money kind, so it gets no `missing_amount` or due-date checks.
  Filed as #312.
- **No "assessment" cue in the filing-letter rule.** The review suggested
  dropping the exemption when the text names an assessment. A filing letter can
  warn that late filing leads to one, so that cue would flag the letters the
  rule exists to leave alone.
- **No limit on how many kinds a household creates.** The cap is on what
  extraction is offered. A household past it gets a warning in the worker log
  and no message in the interface.
- **`POST /api/kinds` does not set a hint on an existing kind.** Any member can
  call it, and changing a kind is a household admin's action.
- **Documents already flagged by the old rule are not touched.** This PR
  changes the rule, not stored flags. Clearing the existing ones is a separate
  decision.
