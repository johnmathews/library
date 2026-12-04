# Mail routed to each household by its own address

> Purpose
>
> Records how mail-in became per household: one mailbox, an address per household, and the
> token in the address the receiving server delivered to as the only thing that picks a
> household. It closes `email.routing`, the last entry in the isolation ledger.

**Date:** 2026-12-04
**Branch:** `worktree-eng-multi-household` (plan unit W27)
**Issues:** #253

## 1. The problem

Before this, the poll filed every message in the one household `LIBRARY_EMAIL_HOUSEHOLD_ID`
named, whatever it was addressed to, and the sender allowlist was the whole instance's. With
more than one household, mail meant for one would land in another.

## 2. Decisions

1. **The token picks the household; `From:` never does.** A household's address is the dropbox's
   with a 128-bit token after the `+`. The recipients are read from `Delivered-To`, then
   `X-Original-To`, and only then from `To:` and `Cc:`, because the first two are written by the
   receiving server and the last by the sender. The first header that names the dropbox decides,
   so a message delivered to A cannot pick B by naming B in `To:`.
2. **Doubt goes to a Rejected folder, never to a household.** Two tokens, no token, an unknown or
   expired one, and a household being erased all move the message to `Library/Rejected`, before
   the allowlist and before any model call. Nothing is filed in the wrong household and nothing is
   dropped.
3. **A token is stored twice.** Its sha256 is what incoming mail is looked up by. It is also
   encrypted with `LIBRARY_SECRET_KEY`, because members must be able to see their address again
   to forward to it. A hash alone could not show it.
4. **Rotation keeps the old address for 7 days**, so mail already forwarded still arrives.
5. **Each household's allowlist denies by default.** The forwarding addresses a member types into
   their settings do not pass, because anyone can type any address there. A member's account email
   passes once it is verified, while the account is active, unless the member is a viewer: a
   viewer cannot upload, so mailing in must not let them file either. This landed after the signup
   work gave accounts a verified email; the branch was rebased onto it.
6. **The old setup keeps working for one release.** With `LIBRARY_EMAIL_ADDRESS` unset, mail
   goes to `LIBRARY_EMAIL_HOUSEHOLD_ID` as before, with a warning at each poll, so deploying the
   code before the `.env` change loses no mail. `--adopt` stores the tag the operator's
   household already uses as its token, on the server's command line only, so its address keeps
   working. The env allowlist counts for that household alone until it is imported.
7. **Logs name a message by its IMAP uid.** One log serves every household, so subjects, senders
   and tokens stay out of it: the routing line gives the household id and the id of the token's
   row. It first gave 8 characters of the token's hash; review pointed out that an adopted tag is
   chosen by a person, so a short unsalted hash of it could be guessed back. The allowlist hold's reason no longer carries the sender either, because
   it is written into the logged decision trace.
8. **Ingest anyway takes the right copy.** The same message delivered to two households sits in
   the Held folder twice. Ingest anyway takes only the copy delivered to one of the held row's
   household's tokens.
9. **Routing waits for the operator's address.** Were `LIBRARY_EMAIL_ADDRESS` set before `--adopt`
   ran, every poll would reject the mail still sent to the old plus-address. The server's `.env`
   is rendered by an ansible role, whose run may start the stack again, so "stop the worker
   first" was not a step to rely on. The poll now leaves the mailbox untouched until that household has its address.
10. **A header naming only the bare dropbox does not decide.** Some servers write the delivered
    address with its `+tag` stripped into `Delivered-To`; stopping there would have rejected every
    message. The next header is read instead. Beside a token in the same header, the bare address
    still makes the message ambiguous.
11. **Rotated-out tokens are kept.** Deleting them after their grace made held mail routed by
    one impossible to ingest after a second rotation. They stay, routing nothing.
12. **The consume folder refuses a household being erased or gone.** The file moves to `failed/`
    with the reason instead of being retried forever.

## 3. What shipped with it

- Three routes for the frontend's Email-in tab (contract C6): any member reads the address and
  senders; an admin rotates the address and replaces the senders.
- `library household email-token` (`--rotate`, `--adopt`) and `import-email-senders`.
- A reset keeps the address and senders; an export leaves the token out and includes the senders;
  erasure deletes both.
- The email-triage settings page counts the household's own allowlist when mail is routed.

## 4. How it was checked

The routing tests were written before the poll code and seen red; the consume refusal too. The
rules added later were mutated away and seen red. Each household filter was mutated away too,
including the rotate, senders and grace lookups in the bypass pass of the isolation harness. The
`email.routing` probe was rewritten with real tokens and seen passing as isolated while still
ledgered. Only then was the entry removed: the ledger is empty, and `--ledger-gate` passes.
