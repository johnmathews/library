# How a household's members see and run its mail-in address

**Question:** how do a household's admins change the senders it accepts mail from, on the
household page's Email-in tab? What stays as it is: the household page, its tabs and their order
(decided in `261203-household-settings`), and the Forward mail start card on an empty household,
which leads to this tab.

**Status:** decided

**Link:** https://claude.ai/artifact/BjC4mjaHDctyfpx4CRiVzQ (private; slug 56df71aa-1d27-4ca4-9e85-ede5bf4fdbf9)

## Options

- **A.** Senders as a list: each address a row with Remove, then an Email field and Add sender.
  Each add or remove saves at once. (Recommended: the same pattern as the Invites tab, an error
  lands on the one address it is about, and on a phone each row is one line.)
- **B.** Senders in one box, one address per line, with Save senders. Quick to paste a long list,
  but one bad line holds up the whole list and the error cannot point at it.

**For review, the same in both:** the address card (the address read-only with Copy address; for
an admin or owner, Get a new address, which asks first because the old address stops after 7
days); after a new address, a banner saying until when the old one keeps working; a member sees
the tab, the address and the list with nothing to change (a viewer still sees only the household's
name and Leave, as decided); while the server has mail-in off, the tab says so and offers nothing
to press; at most 100 senders, with a count.

## Decision

A, the owner via the coordinator, 2026-12-03. Senders as a list with Remove and an Add field;
each change saves at once (the server replaces the whole list, so each save sends it whole, one
at a time). The shared states were accepted as shown. Email-in shows for members and above, not
viewers. Built in W35 part 2.

## Rounds

- **1, 2026-12-03:** the first options.
