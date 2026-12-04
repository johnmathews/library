import { afterEach, describe, expect, it, vi } from 'vitest'
import { hardNavigate, safeRedirect } from '../hardNavigate'

describe('hardNavigate', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('loads the URL as a fresh page, so no store keeps the previous state', () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })

    hardNavigate('/documents?page=2')

    expect(assign).toHaveBeenCalledWith('/documents?page=2')
  })
})

describe('safeRedirect', () => {
  it.each([
    ['/', '/'],
    ['/documents/12', '/documents/12'],
    ['/?page=3#top', '/?page=3#top'],
    ['/oauth/consent?request=req_Ab-9', '/oauth/consent?request=req_Ab-9'],
  ])('keeps the in-app path %s', (input, expected) => {
    expect(safeRedirect(input)).toBe(expected)
  })

  it.each([
    'https://example.com/',
    '//example.com/path',
    '/\\example.com',
    'javascript:alert(1)',
    'documents',
    '',
    // Browsers drop tabs and newlines from a URL, so these become //example.com.
    '/\t/example.com',
    '/\n/example.com',
    '/\r/example.com',
    '/%09/example.com/../../',
    // Same origin when parsed, but its path serialises as //example.com.
    '/.//example.com',
    '/a/..//example.com',
  ])('falls back to the dashboard for %s, which could leave the app', (input) => {
    expect(safeRedirect(input)).toBe('/')
  })

  it('falls back to the dashboard for a missing or repeated parameter', () => {
    expect(safeRedirect(undefined)).toBe('/')
    expect(safeRedirect(null)).toBe('/')
    expect(safeRedirect(['/a', '/b'])).toBe('/')
  })
})
