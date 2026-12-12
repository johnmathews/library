# How an unavailable button looks and behaves

**Question:** the Button card says an unavailable button keeps keyboard focus and fades to 40%, and a working button keeps full colour. The app removes both from the Tab order and fades both to 60%. Which is right? Every other button state stays as it is.

**Status:** decided

**Link:** https://claude.ai/artifact/NJi3ydJTLsR2wSZwzxqTme

## Options

- **A.** Two states, as the Button card says. Unavailable: `aria-disabled`, 40%, reachable with Tab. Working: full colour, `aria-busy`, a label that says what is happening. Neither reacts to a click. About 55 call sites change from `disabled` to a new `busy` prop. (Recommended: it is what the system already says, and a working label stays readable.)
- **B.** One faded state at 40%, reachable with Tab, for unavailable and working alike. The card's "never fade a working button" rule is dropped.
- **C.** The app as it is today: `disabled`, 60%, out of the Tab order. The Button card is rewritten to match.

## Decision

2026-12-12: the owner picked **A** ("A: two states, as the card says"). Recorded in [docs/brand.md](../../../../docs/brand.md) §4. The Button card already says this, so the card is unchanged and `AppButton.vue` moves to it: `disabled` is the unavailable state, and a new `busy` prop is the working state.

## Rounds

- **1, 2026-12-12:** the first options, for issue 309.
