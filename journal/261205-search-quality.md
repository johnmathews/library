# Search quality: question words, full-text passages and the crowding window

The search lane of the search, households and polish run (tracking issue
#276): three units from #105, #163 and #162, worked in the order W1, W2, W3 on
one branch. There is no lane PR: the coordinator merges the three lanes on an
integration branch, runs the full suite once and opens one PR.

## 1. What changed

- **W1, the full-text leg drops question words (#105, in part).**
  - `websearch_to_tsquery` ANDs every word it keeps. "Find every document about
    the solar panel installation" needed "find", "every" and "document" in the
    text as well as the subject. Six of the seven recall cases got no full-text
    hit at all, so hybrid search was the vector leg alone for them.
  - `search.fts_terms` drops English and Dutch question and request words from
    the unquoted part of the query before `semantic_search`'s full-text leg
    parses it. Quoted phrases, `-negations` and `or` pass through. A query with
    nothing else left is searched as written.
  - The vector leg still embeds the whole question. The web UI's keyword search
    (`build_document_query`) keeps AND, and a test pins that.
  - `docs/ask.md` §1.2 holds the header and full-text tables per case and no
    longer names the context header as #105's cause.
- **W2, full-text-only hits carry their passage (#163).** `semantic_search`
  fetches the nearest chunks for every ranked document the vector pool did not
  supply, in the query that already fetched extra passages. Ask's excerpt and
  MCP's passages now have text for those documents, with no change to either
  file. A document with no chunks still has none.
- **W3, the crowding test can fail (#162).** Two tests on `graded_vector`
  replace the old one. Inside the window, the next document comes back. When one
  document holds the whole window, the next is evicted. That second test pins a
  documented limit, not a goal. The `_vector_candidates` docstring no longer
  says an excluded document could not have ranked.

## 2. Decisions

- **No header change and no re-embed (D1).** Every header variant left breadth
  at 0.17 or below, and dropping the sender broke `sender-named-bare-chunk`.
- **Strip, then AND (D2).** A plain OR scored a mean of 0.583 against 0.786:
  every question matched the 50-document cap, and `ts_rank` has no inverse
  document frequency. IDF-aware ranking is #277.
- **The word lists.** The plan's lists, plus "doc", "docs", "say", "says",
  "zegt" and "zien" ("laat me ... zien"). Each group is justified in the
  constants' comments. A test checks that subject words such as "invoice",
  "factuur" and "kiln" stay out.
- **W2 fetches in one query.** `_chunks_per_document` now returns
  `(chunk_index, text, page_number)`, so a full-text-only hit gets its page as
  well as its text. The vector pool's chunk stays the best chunk where there is
  one.
- **W3 writes the window out.** The tests state a pool of 2 and a window of 10
  rather than computing them from `VECTOR_CANDIDATE_FANOUT`. Computed, they would
  move with the constant and a change would land green.

## 3. Evidence

- The production worker ran the recall corpus with the shipped `fts_terms`
  patched in, inside the eval's rolled-back transaction (351 s). Mean 0.833,
  up from 0.786. `passage-buried-clause` went from 0.33 to 0.67. Every other
  case held its baseline (breadth 0.17), and `contract-clause` gained one
  full-text hit, one of its own answers. The binding check runs after deploy.
- Each new test was shown red before it counted:
  - W1's question tests (English and Dutch) fail with the strip reverted.
  - W2's test fails on the old `semantic_search` with `(None, None)`.
  - W3's tests fail when the `DISTINCT ON` collapse is removed, when the fanout
    is 6 and when it is 4.

## 4. Left open

- Breadth stays at 0.17. No solar fixture holds all of "solar", "panel" and
  "installation". Whether the case now measures its own crowders is #278.
- After deploy, the coordinator runs `eval-recall` on production and
  re-records `recall-baseline.json`.
