# Renaming a chart from its page, the sender split, and plainer vocabulary words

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

## 3. Plainer words on the vocabulary page

- On `/vocabulary` the user could not tell **Key** from **Label**, or what
  the **aka** line was. The panel now says **Name**, **Internal ID** and
  **Synonyms** (`Add synonym`, `New synonym`, and the merge page's diff
  lines). The API, code and `docs/facets.md` keep label, key and alias.
- Create a facet asks for the name first and fills the internal ID in from
  it, as the create-value form already did. It says the two cannot be
  changed later, because no route renames or deletes a facet.
- The card explains the labeller, checked against
  `facets/labeller.py`: it sees every facet and value with their synonyms and
  picks at most one value per facet. Each call loads the vocabulary afresh,
  so a change applies from the next document. Documents already in the
  archive are not read again (`label-archive` skips a labelled document
  without `--relabel`). Renaming or merging a value applies at once.
- The success note after creating a facet used to send the reader to
  `library label-archive`, which skips any document that already has a label.
  It now says new documents get the facet and existing ones are not read
  again.

## 4. Tests

- `ChartRuleEditor.spec.ts`: Sender is offered and is not flagged; a chart can
  be split by sender; the name field is filled in; a rename goes in the same
  request; blank and over-long names are refused; a `409` shows on the field.
- `SpendingWorkspaceView.spec.ts`: after a rename, the page title in the app
  bar shows the new name.
- `FacetsPanel.spec.ts`: Name and Internal ID on both forms, the facet's
  internal ID prefilled and then left alone once typed, Synonyms on the value
  row, the explainer's claims, and the new success note.
- `e2e/vocabulary.spec.ts`: the synonym wording in the row and on the merge
  page.
- All of them failed before the change.
