# The inbox folder, pushes for scans, and a quieter Documents page

> Purpose: record why four small changes were made the way they were: pushes
> for scans, the time a document was added, filters that start closed, and the
> rename from "consume" to "inbox".

## 1. Pushes for scans

Scans never sent a push. Pushes went to the person recorded as adding the
document, and a file from the folder has nobody recorded. Setting
`LIBRARY_IMPORT_DEFAULT_OWNER` would have fixed the push and broken something
else: the owner also becomes the addressee when a document names none.

- **No owner means every member.** Each still needs their own keys and opt-in.
- **An owner who left still means nobody,** as before. Only documents with
  nobody recorded changed.
- **Refused files push too.** A scan that lands in the failed folder was silent,
  which is the case where a push matters most. It uses the "processing error"
  opt-in, so there is no new setting.

## 2. The time a document was added

- **48 hours, counted from the moment it was added,** in every layout.
- **The list showed the UTC date.** A scan added just after midnight in
  Amsterdam showed the day before. Added and Edited now use the reader's zone.

## 3. Filters that start closed

- **Closed every time, on every device.** Remembering the last state would bring
  the busy page back for anyone who opened the filters once.
- **Only Options closes them.** Closing on an outside click would move the list
  just as someone reaches for it.
- **Facets gained chips.** A closed panel would otherwise hide why a list is
  short.
- **Sort, Layout, Saved views and Fields stay out,** by the owner's choice.

## 4. Consume is now inbox

- **Old setting names keep working.** The image deploys itself within a minute
  of a merge, before the host's compose file can change, so for a while the new
  code runs on the old names.
- **The archive default moved too,** from `consumed` to `processed-documents`.
- **Ingestion events keep `consume`.** They record what happened at the time.
- **Older journal entries keep the old word** for the same reason.

## 5. Found after the merge

A documentation audit and a code review of #323, both by fresh readers, found
what its author had missed. All confirmed in the code and fixed the same day:

- **The refused-file push linked to `/documents`,** which is not a page. It was
  copied from the dropped-attachments push, wrong for as long, and the test
  asserted the wrong address.
- **The compose default folder moved without a word.** A scan folder mounted over
  `/data/consume` would have piled up unread. The worker now warns, and the
  changelog says what to do. The live server sets its folder, so it never
  applied there.
- **A file too large still pushed while its household was being erased.** The
  household is now checked first.
- **The review filter had no chip,** although every active filter was meant to.

## 6. What is deliberately not done

- **A deleted account's documents push to everyone.** Deleting an account clears
  who added its documents, so they look like scans. Telling them apart needs a
  new column, for a rare push.
- **A bulk paperless import stays silent.** One push per imported document would
  be hundreds at once.
