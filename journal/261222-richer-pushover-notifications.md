# Pushes that say what the document is

> Purpose: record what a Pushover push about a document now says, and why its
> picture is optional and rendered on the spot.

A push used to say only `"<title>" finished processing.` The sender, type,
amount and dates were already on the document by then, and unused.

## 1. What changed

- **Text.** The title is the bold line. Below it: sender and type, amount and
  due date, document date and addressee, then the summary. A problem goes in
  front of the title ("Needs review: ..."). Missing details are left out.
- **Picture.** Settings, Notifications has "Include a picture of the first
  page". With it on, document pushes carry a JPEG of page one.

## 2. Decisions

- **The picture is off by default.** It uploads a page of a private document
  to a third party and can show on a lock screen, so each user chooses it.
- **The amount says what it is.** "€20.00" alone reads as a sum to pay, which
  is wrong for a refund or a cover limit.
- **The worker renders the page itself.** The thumbnail is a separate job and
  the worker runs one job at a time by default, so the thumbnail does not
  exist yet when the push goes out. It is also only 480 px wide.
- **Duplicate pushes reuse the thumbnail.** They are often sent from the web
  server, where the PDF renderer, which is not thread-safe, does not belong.
- **A bad picture never costs the push.** If Pushover refuses it, the text is
  sent alone. That second try happens only after an outright refusal, because
  after a timeout or a server error it could deliver the push twice.

## 3. Along the way

- **PDF pages are bounded before they are drawn.** A page a few points wide,
  scaled up to the target width, asked for billions of pixels. The pixel count
  and the longest side are now capped, for thumbnails too.
- **Three new advisories failed the dependency audit.** Two npm ones, both
  dev-only, were fixed in the lockfile. Pillow's (GHSA-rr9w-vmjp-9cg9) has no
  release with the fix yet, and nothing here uses `ImageMath`, so it is held
  until 13.1.0.
