<script setup lang="ts">
/**
 * The document's title as its own field: click it and type, as in a Linear
 * issue. Modelled on the tracker app's TitleField
 * (`tracker/src/components/ui/title-field/TitleField.vue`): a
 * `contenteditable="plaintext-only"` span with `role="textbox"`, rendered
 * INSIDE the page's `<h1>` so the heading still reads as the title.
 *
 * - Enter saves and leaves the field (not while an input method is composing).
 * - Escape puts the stored title back and leaves the field.
 * - Leaving the field (a click or Tab away) saves.
 * - An emptied title is never saved: leaving it puts the stored one back.
 * - The title is one line: spaces and line breaks run together, paste included.
 *
 * It emits `save` only for a trimmed, non-empty title that differs from the
 * stored one; the page owns the PATCH. At rest it looks like the heading (no
 * edge, no fill); hover gives a `tile` fill and editing the 2px `focus` ring
 * (mockup `brand/design-system/mockups/261211-document-detail/`, "How editing
 * in place looks"). Not editable (a viewer) → plain text, no textbox.
 *
 * The text is written into the element by hand (`show`), never rendered by
 * Vue, so a re-render can never move the caret while someone is typing.
 */
import { onMounted, ref, useTemplateRef, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    /** The stored title; null for a document that has none. */
    value: string | null
    /** False for someone who may not change the document: plain text. */
    editable: boolean
    /** Shown in place of a missing title. */
    placeholder?: string
    /** The id of the save error shown under the heading, when there is one. */
    errorId?: string
  }>(),
  { placeholder: 'Untitled document', errorId: undefined },
)

const emit = defineEmits<{ save: [value: string] }>()

const el = useTemplateRef<HTMLElement>('el')
/** What the field holds now, one line. Starts as the stored title. */
const draft = ref(props.value ?? '')
const focused = ref(false)
/** Enter or Escape is leaving the field: the blur that follows saves nothing more. */
let leaving = false

const oneLine = (text: string): string => text.replace(/\s+/g, ' ')

/** Whether the placeholder stands in for an empty, unfocused field. */
const showingPlaceholder = ref(false)

/** Writes the draft (or the placeholder) into the element, unless it already says it. */
function show(): void {
  const node = el.value
  if (!node) return
  const placeholder = !draft.value && !focused.value
  showingPlaceholder.value = placeholder
  const text = placeholder ? props.placeholder : draft.value
  if (oneLine(node.textContent ?? '') !== text) node.textContent = text
}

// Fill the element when it mounts, and again if it mounts later (the field
// becoming editable).
onMounted(show)
watch(el, show)

// A new stored title (a save landing, or a refresh) replaces the field's text,
// but never while someone is typing in it.
watch(
  () => props.value,
  (value) => {
    if (focused.value) return
    draft.value = value ?? ''
    show()
  },
)

function onInput(): void {
  const node = el.value
  if (!node) return
  const text = node.textContent ?? ''
  // An emptied field can keep a stray <br>: clear it.
  if (!text && node.childNodes.length) node.replaceChildren()
  draft.value = oneLine(text)
}

/** Saves the draft when it is a real, changed title; an empty one goes back. */
function commit(): void {
  const title = draft.value.trim()
  if (!title) {
    draft.value = props.value ?? ''
    return
  }
  draft.value = title
  if (title !== (props.value ?? '')) emit('save', title)
}

function leave(): void {
  leaving = true
  el.value?.blur()
  leaving = false
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter') {
    // No new line in a title; an input method's Enter only finishes its word.
    // WebKit ends the composition first and then sends that Enter with
    // isComposing false, marking it with keyCode 229 instead.
    event.preventDefault()
    if (event.isComposing || event.keyCode === 229) return
    commit()
    leave()
  } else if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    draft.value = props.value ?? ''
    leave()
    show()
  }
}

/** Paste keeps the words only, on one line. */
function onPaste(event: ClipboardEvent): void {
  event.preventDefault()
  const text = oneLine(event.clipboardData?.getData('text/plain') ?? '')
  const inserted =
    typeof document.execCommand === 'function' && document.execCommand('insertText', false, text)
  if (inserted) return
  const selection = window.getSelection()
  if (!selection?.rangeCount) return
  const range = selection.getRangeAt(0)
  range.deleteContents()
  range.insertNode(document.createTextNode(text))
  range.collapse(false)
  onInput()
}

function onFocus(): void {
  focused.value = true
  // The placeholder is not part of the title: typing starts from empty.
  if (showingPlaceholder.value && el.value) {
    el.value.replaceChildren()
    showingPlaceholder.value = false
  }
}

function onBlur(): void {
  focused.value = false
  if (!leaving) commit()
  show()
}
</script>

<template>
  <span
    v-if="editable"
    id="edit-title"
    ref="el"
    contenteditable="plaintext-only"
    role="textbox"
    tabindex="0"
    aria-label="Title"
    :aria-invalid="errorId ? 'true' : undefined"
    :aria-describedby="errorId"
    data-testid="inline-title"
    spellcheck="false"
    class="-mx-1.5 inline-block max-w-[calc(100%+0.75rem)] min-w-[2ch] cursor-text rounded-sm px-1.5 break-words whitespace-pre-wrap transition-colors hover:bg-tile focus:bg-panel focus:outline-2 focus:outline-offset-0 focus:outline-focus"
    :class="showingPlaceholder ? 'text-ink-secondary' : ''"
    @input="onInput"
    @keydown="onKeydown"
    @paste="onPaste"
    @focus="onFocus"
    @blur="onBlur"
  />
  <span v-else data-testid="inline-title">{{ value ?? placeholder }}</span>
</template>
