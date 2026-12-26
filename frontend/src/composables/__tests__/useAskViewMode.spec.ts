import { beforeEach, describe, expect, it } from 'vitest'
import { nextTick, ref } from 'vue'
import { ASK_VIEW_MODE_STORAGE_KEY, useAskViewMode } from '../useAskViewMode'

describe('useAskViewMode', () => {
  beforeEach(() => {
    // No vi.resetModules() here, and that is the point: the composable builds
    // its storage ref inside the function, so clearing storage is enough to
    // isolate a test. If this ever stops being true, something has become a
    // module-level singleton and should be moved back inside.
    localStorage.clear()
  })

  it('defaults to document mode on a wide screen', () => {
    const { viewMode, effectiveViewMode, isDocumentMode } = useAskViewMode(ref(true))
    expect(viewMode.value).toBe('document')
    expect(effectiveViewMode.value).toBe('document')
    expect(isDocumentMode.value).toBe(true)
  })

  it('renders conversation mode on a large screen once selected', () => {
    const { viewMode, effectiveViewMode, isDocumentMode } = useAskViewMode(ref(true))
    viewMode.value = 'conversation'
    expect(effectiveViewMode.value).toBe('conversation')
    expect(isDocumentMode.value).toBe(false)
  })

  it('renders conversation on a narrow screen without overwriting a document preference', () => {
    // The clamp decides what a phone renders; it must not write back. A clamp
    // that stored its fallback would silently reset every desktop user who
    // ever opened Ask on a phone.
    localStorage.setItem(ASK_VIEW_MODE_STORAGE_KEY, 'document')
    const { viewMode, effectiveViewMode, isDocumentMode } = useAskViewMode(ref(false))
    expect(viewMode.value).toBe('document')
    expect(effectiveViewMode.value).toBe('conversation')
    expect(isDocumentMode.value).toBe(false)
    expect(localStorage.getItem(ASK_VIEW_MODE_STORAGE_KEY)).toBe('document')
  })

  it('follows the screen ref reactively in both directions', async () => {
    const isLargeScreen = ref(true)
    const { viewMode, effectiveViewMode } = useAskViewMode(isLargeScreen)
    viewMode.value = 'document'
    expect(effectiveViewMode.value).toBe('document')

    isLargeScreen.value = false
    await nextTick()
    expect(effectiveViewMode.value).toBe('conversation')

    isLargeScreen.value = true
    await nextTick()
    expect(effectiveViewMode.value).toBe('document')
  })

  it('persists the preference under a versioned library: key', async () => {
    const { viewMode } = useAskViewMode(ref(true))
    viewMode.value = 'conversation'
    await nextTick()
    expect(ASK_VIEW_MODE_STORAGE_KEY).toBe('library:ask-view-mode-v3')
    expect(localStorage.getItem(ASK_VIEW_MODE_STORAGE_KEY)).toBe('conversation')
  })

  it('honours a preference stored before the composable is called', () => {
    // Seeds the NON-default, so this proves storage is actually read.
    localStorage.setItem(ASK_VIEW_MODE_STORAGE_KEY, 'conversation')
    const { viewMode, effectiveViewMode } = useAskViewMode(ref(true))
    expect(viewMode.value).toBe('conversation')
    expect(effectiveViewMode.value).toBe('conversation')
  })

  it('ignores the v2 key, which holds the old default for everyone', () => {
    // useStorage wrote 'conversation' into every browser that opened Ask while
    // it was the default. Reading that key would keep the old layout for
    // exactly the people the new default is for.
    localStorage.setItem('library:ask-view-mode-v2', 'conversation')
    const { viewMode } = useAskViewMode(ref(true))
    expect(viewMode.value).toBe('document')
  })

  it('shares the preference across instances', async () => {
    const first = useAskViewMode(ref(true))
    first.viewMode.value = 'conversation'
    await nextTick()
    const second = useAskViewMode(ref(true))
    expect(second.viewMode.value).toBe('conversation')
  })

  it('exposes the two modes in render order', () => {
    const { modes } = useAskViewMode(ref(true))
    expect(modes.map((m) => m.value)).toEqual(['conversation', 'document'])
  })
})
