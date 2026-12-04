# How a person makes and runs their own account

**Question:** how do the new account pages prove a person at signup, ask for the signup password
when confirming an address, and lay out Settings → Account? What stays as it is: the sign-in card
(every new page uses it), the app shell and Settings' other tabs.

**Status:** decided

**Link:** https://claude.ai/artifact/KLyeURk2hDe7X5yi5oQjqo (private)

## Options

**Question 1, the signup form's check against automated signups (ALTCHA)**

- **1A.** A visible "I'm not a robot" box above Create account. Ticking it runs a few seconds of
  proof of work in the browser. (Recommended: the person sees why the button waits, and a screen
  reader announces it like any checkbox.)
- **1B.** No box. Pressing Create account runs the same check first, and the button reads
  "Checking…".

**Question 2, when /verify-email asks for the password chosen at signup**

- **2B.** The link alone first; the password field only when the server asks for it (an account
  made by signing up). (Recommended: a person whose account an operator made never sees a field
  they have no use for.)
- **2A.** The password field from the start.

**Question 3, Settings → Account**

- **3A.** Three cards on a new first tab: Email (confirmed or not, with "Send the link again"),
  Change password in place, and Delete your account in a red-titled card that lists what goes,
  asks for the password, then asks once more. (Recommended: all of it in view, like Household's
  Export and delete.)
- **3B.** Rows (Email, Password, Delete account) whose buttons open dialogs.

**For review, the same in every answer:** /login with "Email or username", "Forgot your
password?" and, while signup is on, "Create an account"; the server's own too-many-tries message;
"Check your email" after signup and after forgot-password; /reset-password; /terms and /privacy.

## Decision

1A, 2B, 3A, the owner via the coordinator, 2026-12-03. A visible ALTCHA box above Create
account; /verify-email asks for the signup password only after the server's `403`; Settings →
Account as three cards with the delete card in view. The shared screens were accepted as shown,
with one difference from the real component: "Forgot your password?" sits under the password field
(`AppInput` has no slot beside its label). Built in W33.

## Rounds

- **1, 2026-12-03:** the first options. Before publishing: the rows option no longer shows a
  "password changed" date (no route gives one), and the 429 stage notes that the message is the
  server's own.
