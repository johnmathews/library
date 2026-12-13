The button: a violet primary for the one action that matters on a screen, an outline button for the rest, a ghost for a quiet action inside a panel, a square or round icon button, two tinted buttons for an action that costs something (red to destroy, orange to redo), and a solid green button to resolve a finding.

## Use

- **Primary:** `brand-fill` with `on-brand` text, `radius-sm`, 34px tall, `type-label` at 13.5px. One per screen or dialog: "Upload", "Add comment", "Show 12", "Delete permanently".
- **Outline:** `panel` fill, 1px `control-border`, `ink` text. Everything that is not the main action: "Download", "Open", "Restore".
- **Ghost:** no fill or edge, `brand` text. Only inside a popover or dialog footer, beside a primary ("Clear").
- **Icon:** 34px square, or round in the header. Always has an `aria-label` ("Previous document", "Copy answer", "Dark mode").
- **Danger:** `deficit-tint` fill and edge, `error-ink` label and icon. For an action that destroys something: "Delete document". One per screen, never the main action, always with its verb and an icon, and set apart from the other actions with a line saying what it does.
- **Caution:** `caution-tint` fill and edge, `caution` label and icon. For an action that redoes work and may overwrite details: "Re-run extraction". Orange, never the `attention` yellow, which means the owner has something to do.
- **Confirm (Resolve):** `confirm-fill` with `on-confirm` text, 30px tall, `type-label` at 13.5px, a 1px edge in `confirm-fill`. For marking a review finding resolved: "Resolve" on the review strip beside its reason, and a tick alone in the flagged field's row, named for the field (`aria-label="Resolve Amount"`). Solid, so it reads as an action: the pale `confirm` on `confirm-tint` is the result (Resolved, the field's tick, the Verified line), never a button. **Resolve all** is the outline version: `confirm` text and a `confirm` edge on `panel`, with a `confirm-tint` hover. Green here never means money.
- **Red is for destroying, never for emphasis.** A red button only ever destroys something, and red still also means something failed. The step that confirms a destructive action is the primary of its confirming Dialog, named by its verb ("Delete permanently"): the danger button opens the confirmation, the primary carries it out.
- Labels are a verb and its object in sentence case. Icons sit left of the label at 16px.

## States

- Hover: outline and ghost take a `tile` fill; the primary brightens 10%; the confirm button darkens to `confirm`, which keeps its label at 7:1 where brightening would drop it below 4.5:1; danger and caution keep their tint and their edge takes the label's colour, so the label's contrast never changes.
- Focus: a 2px ring in `focus` (ink) at a 2px offset, on every variant. The ring sits on the surface around the button, so it takes the surface's contrast colour, not the label's: a white ring around a violet button vanishes on a white card.
- Working: full colour, `aria-busy="true"`, and the label says what is happening ("Uploading… 2 of 5", "Extraction running…", "Deleting…"). Never fade it.
- Unavailable: `aria-disabled="true"` at 40% opacity, never the `disabled` attribute, which drops focus.

## You provide

The label, the action, and the icon if any. In the app: `components/app/AppButton.vue`. `primary` is `brand-fill`, `secondary` is the outline, `danger` is the red tint, `caution` the orange tint, `confirm` the solid green (with an `outline` look for Resolve all), and `inverse` stays only on a violet confirmation panel. `warning` is an older name that still renders as the outline button, so its call sites keep working; a new destructive action uses `danger`. A confirming action (ConfirmDialog, the delete confirmation page) is the primary. The two states are props: `disabled` is unavailable, and `busy` is working, with `busy-label` for the label to show meanwhile ("Saving…"). A button in either state stays in the Tab order and does nothing when clicked; a button that is both shows as working.
