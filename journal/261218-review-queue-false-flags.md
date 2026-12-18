# Two review flags that kept coming back

> Purpose: record why two kinds of document kept landing in the review queue
> with nothing wrong with them, and what changed so they stop.

Working the review queue one document at a time showed two flags the person
cleared by hand every time. Both came from extraction, and both could be
traced from data already stored on the live server, without re-running
anything.

## 1. A company letter with a generic greeting got no recipient

A letter addressed to a company in the household, opening "Geachte heer,
mevrouw", came back with `recipient_name: null`, so `missing_recipient`
flagged it. The stored `reasoning_note` on an earlier one said it outright:
the recipient is the company, "but no individual name is specified in the
salutation".

The prompt defined the recipient as "the person" the document is addressed
to, and called the salutation the strongest signal. It never mentioned the
address block or said a company can be the recipient. With a greeting that
names no one, the model read the letter as having no recipient.

- **Prompt `2026-12-18.1`.** The recipient is a person or an organisation.
  When the salutation names no one, the name above the street address is the
  recipient. The return address ("Retouradres") and the letterhead are not
  the address block. `addressee_raw` takes the address block's first line in
  that case.
- **Measured on the production model.** On the stored text of the two
  affected letters, run four times each: the old prompt named the company 0
  of 4 times on one and 3 of 4 on the other. The new prompt did 4 of 4 on
  both. Controls kept their answers: a letter greeting a household member by
  name, a tax letter with a generic greeting above a person's address, a
  manual, and a "Beste klant" email.
- **Loose recipient matching.** One of those runs wrote the company's
  "B.V." without its final period. `match_existing_recipient` compared names
  exactly apart from case, so that would have created a near-duplicate
  recipient. It now falls back to a match that ignores punctuation and
  spacing, and the oldest recipient wins when several match. An exact match
  still wins first.
- **Not done.** No matcher that scans the text for known recipient names:
  the household's recipient list holds generic words ("Klant", "Debiteur",
  "Board") that would match ordinary text. Consume-folder scans still have no
  uploader fallback (rung 3), which matters only when the prompt misses.

## 2. A correct monthly energy total failed amount_grounding

A dual-fuel supplier's monthly overview prints an electricity total and a gas
total, never their sum. The extracted amount is the sum, which is right, and
`amount_grounding` flagged it every month because the sum's digits are
nowhere in the text.

Over every stored document with an amount that extraction read from text
(346), exactly five amounts were ungrounded, all of them these overviews.
Each equals exactly one pair of printed figures.

- **An amount equal to two distinct printed money figures is grounded.**
  `_printed_amounts` parses two-decimal figures in Dutch and English
  grouping, signed. Dates and grouped integers do not parse.
- **Distinct figures only.** An email prints each figure twice (a plain and
  a formatted copy), so x + x would ground any doubled figure.
- **Two terms only.** Every extra term widens what a wrong amount can match
  by chance, and no document needed three.
- Run over the same 346 amounts, the new rule changes the outcome for those
  five and no others.
