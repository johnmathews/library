# How the demo says it is a demo

**Question:** how a visitor inside the public demo learns it is one, and how a visitor on the sign-in page gets in. Everything else on both screens stays as it is.

**Status:** decided

**Link:** https://claude.ai/artifact/LRYhkUA3atFtm2FkXdgmVL

## Options

1. The demo notice inside the app
   - **A.** A strip above the header on every page: `tile` ground, `ink` text, 30px.
   - **B.** The system's information Banner as the first line of each page's content; Ask's full-height layout leaves it out. (Recommended: no new component or colour.)
   - **C.** A "Demo" chip (`brand-tint`, `brand-on-tint`) beside the page title, plus the information Banner on Documents only.
2. Try the demo on the sign-in page
   - **D.** An "or" rule and a secondary "Try the demo" button under Sign in, with one line saying what it opens. (Recommended: one card, found without scrolling on a phone.)
   - **E.** A separate `tile` card below the unchanged sign-in card.

## Decision

2026-12-05: the owner picked **B** for the notice ("B. Banner at top of pages (Recommended)") and **D** for the sign-in page ("D. Second button under Sign in (Recommended)"). The copy follows the page: "Demo library. The documents are made up, and everything resets every night." and "A library of made-up documents. No account needed." Recorded in the public-demo plan (W6) and ADR 0003.

## Rounds

- **1, 2026-12-05:** the first options.
