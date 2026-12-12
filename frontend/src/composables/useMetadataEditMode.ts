import { ref, type Ref } from 'vue'

/**
 * Shared, ephemeral "arranging the document page" flag (decision D2 of the
 * 2026-12-11 plan: Edit mode became Arrange).
 *
 * While it is on, the document-detail page shows the card drag handles, the
 * hero field chooser and Reset layout. It opens NO field editor: since
 * 2026-12-11 the title and every metadata value edit in place, one field at a
 * time, with no mode (`InlineTitle`, `DocumentMetadataEditor`). The name is
 * historical — until then this flag was the page-wide "Edit mode" that opened
 * every editor at once — and is kept because `useDocumentLayout`'s spec and
 * comments refer to it.
 *
 * This is singleton state (a module-level ref, not a `useStorage`): it is
 * intentionally NOT persisted, so a reload or SPA navigation never comes back
 * arranging. The document-detail view resets it to false on unmount and when
 * it moves to another document.
 */

const editMode = ref(false)

function toggle(): void {
  editMode.value = !editMode.value
}

function setEditMode(value: boolean): void {
  editMode.value = value
}

export interface MetadataEditMode {
  /** Ephemeral "arranging the page" flag (not persisted). */
  editMode: Ref<boolean>
  toggle: () => void
  setEditMode: (value: boolean) => void
}

export function useMetadataEditMode(): MetadataEditMode {
  return {
    editMode,
    toggle,
    setEditMode,
  }
}
