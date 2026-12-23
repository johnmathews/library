# How the Documents page keeps its filters out of the way

**Question:** how do the filters look once they are opened? They start closed; focusing the search or
pressing Options opens them, and only Options closes them. The to-do strip, the count and the
Sort, Layout, Saved views and Fields row stay as they are.

**Status:** decided

**Link:** https://claude.ai/artifact/FM6vWXQgZSMCQV5cABbiCr

## Options

- **A. One card.** The filters sit in one `panel` card with `shadow-card`, under the captions "Filter
  by" and "Matters". (Recommended: it reads as one thing that opened, and stays apart from the
  documents.)
- **B. Plain rows.** The same rows as before, straight on the page, with no card and no captions.

## Decision

**A, one card** ("A"), 2026-12-23, after trying it in the app on the local stack. Listed in `docs/brand.md` §4.

## Rounds

- **1, 2026-12-23:** A and B, both live, with the closed page shown first.
