# A built-in Tax kind

Tax letters had no kind of their own. The extractor filed municipal levies
under `utility-bill` and everything else from a tax authority under `letter`
or `other`. This entry records what changed and why (W1 of the document-page
and Tax-kind run). Real titles, senders and amounts stay out of it: the
repository is public.

## 1. Decision

- **Tax** is an assessment, demand, refund decision, return request or other
  letter from a tax authority about tax: the national tax office, a
  municipality's tax department, a water board.
- **Utility bill** shrinks to a recurring charge from an energy, water,
  telecom or internet provider. Property tax, waste and sewer charges move to
  Tax.

## 2. What changed

- `tax` joins `KindSlug` and `DEFAULT_KINDS`, so extraction may assign it and a
  new household starts with it.
- Migration 0096 inserts the `tax` kind into every existing household that
  lacks one, by `(household_id, slug)`. A household that made its own `tax`
  kind keeps it, whatever it is named. The downgrade deletes only a kind named
  "Tax" that no document uses.
- The extraction prompt carries the tax rule and the narrower utility-bill
  rule; `PROMPT_VERSION` is `2026-12-11.1`. Existing documents keep their kind
  until re-extracted or edited (reclassifying the archive is a separate unit).
- `CONCEPT_TO_KIND` maps "tax", "taxes" and "belasting" to `tax`, so a model
  that passes one of those as a kind filter is pointed at the slug.
- The demo household's municipal tax assessment is now kind `tax`.
