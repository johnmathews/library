# How a person picks the household they work in

**Question:** how does a person see which household they work in, switch to another, and choose
one when they must? What stays as it is: the header bar, the user menu's Settings and Sign out
items, and the rest of the consent page.

**Status:** decided

**Link:** https://claude.ai/artifact/VsmYN8NxNvLRKvRbupvsHP (private)

## Options

- **A.** Households in the menu under the name. After the name and username, a "Household"
  section (`type-label`, `ink-secondary`) lists every membership as a menu row: the name in `ink`,
  the role in `ink-secondary` on the right. The current one has the sidebar's active look
  (`brand-tint`, `brand-on-tint` at 650) and a check, and is not a button. Then a "Create
  household" row (plus icon, `brand`), then Settings and Sign out. Menu width
  `--candidate-menu-width: 264px`, rows `36px`. The same rows make the full-page "Choose a
  household" card after a fresh sign-in. The consent page keeps its radios, each with the role as
  a caption, in the same order and words. "Create household" opens a dialog: a Name field with the
  hint "You will be its owner. You can rename it later.", then Cancel and Create household.
  (Recommended: switching is one press from any page, and the same list is learned once.)
- **B.** One line and a dialog. The menu shows "Working in Home" under the username and one
  row, "Switch household" (menu width `232px`). That row opens a "Switch household?" dialog of
  radios (name, role as caption), with "Create household" as a text link under them, then Cancel
  and Switch. On a phone it opens as a drawer from the bottom. The choose page and the consent
  page use the identical radio list. Create household opens the same dialog as in A.

## Decision

A, households in the menu under the name (the owner's pick, 2026-12-03). Built in W34: `HouseholdList` rows in AppHeader's menu and on the choose page, `CreateHouseholdDialog`, and role captions on the consent page's radios.

## Rounds

- **1, 2026-12-03:** the first options, A and B. The choose page's sentence from the brief had a
  semicolon, which the voice rules don't allow, so it is two sentences: "Choose the one to work
  in. You can switch later from the menu under your name."
