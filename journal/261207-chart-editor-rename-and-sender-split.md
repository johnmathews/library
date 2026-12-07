# Renaming a chart from its page, and the sender split

On a chart's page, the rule editor showed a production chart's split as
"sender (no longer in the vocabulary)", and the page had no way to rename the
chart. Both came from one look at the editor on a phone.

## 1. The sender split was called stale

- `sender` is a split axis the chart engine has always had
  (`library.charts.query.SENDER_SPLIT`). The draft prompt offers it, and
  `_validate_split` in `api/spending.py` accepts it.
- `ChartRuleEditor`'s Split by list held only the vocabulary's facets, and it
  judged the chart's `default_split` against that list. A sender split failed
  that check, so it rendered as a disabled "no longer in the vocabulary"
  option.
- Apply still sent `sender`, so nothing broke on save. But once the split was
  changed, sender could not be picked again.
- Fix: the list is now no split, the facets, then **Sender**
  (`SENDER_SPLIT` in `api/spending.ts`). Only a facet key missing from the
  vocabulary is flagged.

## 2. Renaming from the chart's page

- Rename lived only in the board card's ⋯ menu. On the chart's page the user
  looked for it beside the title and found only **Edit rule**.
- The editor now opens with a **Name** field, saved by the same Apply in the
  same `PATCH /api/spending/{id}`. The API already took `name` there, with a
  `409` for a name another chart in the household has, so the change is
  frontend only.
- The name is sent only when it changed. A blank name, or one over the API's
  120 characters, is refused before any request. A `409` shows under the
  Name field, and the drafts stay on screen.
- The trigger now reads **Edit chart**, since it edits more than the rule.
  The test id `workspace-edit-rule` is unchanged.
- The card menu keeps its Rename. Renaming is the one action that is on both.

## 3. Tests

- `ChartRuleEditor.spec.ts`: Sender is offered and is not flagged; a chart can
  be split by sender; the name field is filled in; a rename goes in the same
  request; blank and over-long names are refused; a `409` shows on the field.
- `SpendingWorkspaceView.spec.ts`: after a rename, the page title in the app
  bar shows the new name.
- All of them failed before the change.
