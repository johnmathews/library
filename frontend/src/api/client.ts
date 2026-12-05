/**
 * Typed fetch wrapper for the Library API.
 *
 * Contract (docs/api.md §1.9): the browser authenticates with the
 * `library_session` httpOnly cookie; state-changing requests must echo the
 * readable `library_csrftoken` cookie in an `X-CSRF-Token` header.
 */

import { hardNavigate, isLeaving } from '@/utils/hardNavigate'

export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  /**
   * The parsed JSON error body, when the server returned a JSON object (e.g. a
   * 409 conflict that carries extra fields beyond `detail`). `null` when the
   * body was empty or not JSON. Callers narrow it to a known shape per endpoint.
   */
  readonly body: Record<string, unknown> | null

  constructor(status: number, detail: string, body: Record<string, unknown> | null = null) {
    super(`API error ${status}: ${detail}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.body = body
  }
}

export const CSRF_COOKIE = 'library_csrftoken'
export const CSRF_HEADER = 'X-CSRF-Token'
const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

/**
 * The household a successful JSON response worked in (docs/api.md §1.9.5).
 * Auth routes, errors, files and event streams do not carry it.
 */
export const HOUSEHOLD_HEADER = 'X-Library-Household'

/** The household this page loaded for; null until /api/auth/me names one. */
let expectedHousehold: number | null = null

/** Called by the auth store whenever it learns the household the page works in. */
export function setExpectedHousehold(id: number | null): void {
  expectedHousehold = id
}

const RELOAD_MARK = 'library:household-reload-at'
/** A second mismatch this soon after a reload is the server disagreeing, not a switch. */
const RELOAD_QUIET_MS = 10_000

function reloadedRecently(): boolean {
  try {
    const at = Number(sessionStorage.getItem(RELOAD_MARK))
    return Number.isFinite(at) && Date.now() - at < RELOAD_QUIET_MS
  } catch {
    return false
  }
}

function markReload(): void {
  try {
    sessionStorage.setItem(RELOAD_MARK, String(Date.now()))
  } catch {
    // Storage refused (private mode): reload anyway, unguarded.
  }
}

/** Holds this tab's own switch has open (holdHouseholdChecks). */
let holds = 0
/** Answers held by a switch, each waiting to be checked again when it ends. */
let held: Array<() => void> = []

/**
 * While this tab switches household, an answer from the new household is
 * expected and must not start a reload of its own (which would replace the
 * switch's destination). Returns the release, for a switch that failed.
 */
export function holdHouseholdChecks(): () => void {
  holds += 1
  let released = false
  return () => {
    if (released) return
    released = true
    holds -= 1
    if (holds > 0) return
    // A refused switch must not leave what it held hanging: check each again.
    const waiting = held
    held = []
    for (const recheck of waiting) recheck()
  }
}

/** Resolves when this tab's switch ends (every hold released). */
function switchEnded(): Promise<void> {
  return new Promise((resolve) => held.push(resolve))
}

/** Shown when a reload just happened and another household answers again. */
export const STALE_TAB_DETAIL =
  'Another tab switched to a different household, so this tab is out of date. Reload the page.'

type HouseholdCheck = 'ok' | 'hold' | 'switching' | 'stale'

/**
 * Whether the answer may reach the page. It may not when it came from another
 * household than the page loaded for: another tab of this browser session
 * switched (tabs share the session cookie), or this tab is switching. A
 * switch elsewhere reloads the page on the dashboard (D13), because the page
 * it is on may belong to the old household; a second one within the quiet
 * time is refused instead, so a server that disagrees cannot loop the page.
 * While this tab switches, a mismatch is 'switching': it waits for the switch.
 */
function checkHousehold(response: Response): HouseholdCheck {
  // `?.`: hand-built test doubles of Response often carry no headers.
  const header = response.headers?.get(HOUSEHOLD_HEADER) ?? null
  if (header === null || expectedHousehold === null) return 'ok'
  if (header === String(expectedHousehold)) return 'ok'
  if (holds > 0) return 'switching'
  if (reloadedRecently()) return 'stale'
  markReload()
  hardNavigate('/')
  return 'hold'
}

/**
 * The households contract (docs/api.md): every write names the household this
 * page works in. When the session now works in another (another tab
 * switched), the server refuses before doing anything: 409 with
 * `code: "household_changed"`. Reads are not checked; their answers carry
 * `X-Library-Household` instead (checkHousehold).
 */
export const EXPECTED_HOUSEHOLD_HEADER = 'X-Library-Expected-Household'
export const HOUSEHOLD_CHANGED_CODE = 'household_changed'

/** The value a write sends in EXPECTED_HOUSEHOLD_HEADER; null sends none. */
export function expectedHouseholdHeader(): string | null {
  return expectedHousehold === null ? null : String(expectedHousehold)
}

/** Whether an error body is C3's refusal. */
export function isHouseholdChanged(status: number, body: Record<string, unknown> | null): boolean {
  return status === 409 && body?.code === HOUSEHOLD_CHANGED_CODE
}

/**
 * A write was refused as household_changed: reload on the dashboard, as for an
 * answer from another household. Returns false, and reloads nothing, within
 * the quiet time after a reload or while this tab switches (its own switch
 * moves the page): the caller then reports the refusal.
 */
export function followHouseholdChange(): boolean {
  if (holds > 0 || reloadedRecently()) return false
  markReload()
  hardNavigate('/')
  return true
}

/** Read a cookie value by name; null when absent. */
export function getCookie(name: string): string | null {
  for (const part of document.cookie.split(';')) {
    const eq = part.indexOf('=')
    if (eq === -1) continue
    if (part.slice(0, eq).trim() === name) {
      return decodeURIComponent(part.slice(eq + 1).trim())
    }
  }
  return null
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  /** JSON-serialised unless it is FormData. */
  body?: unknown
  query?: Record<string, string | number | boolean | undefined>
  signal?: AbortSignal
}

/**
 * Perform an API request. Resolves with the parsed JSON body (or undefined
 * for 204 responses); rejects with `ApiError` carrying the normalised
 * `detail` string for any non-2xx response.
 */
export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers = new Headers({ Accept: 'application/json' })

  if (!SAFE_METHODS.has(method)) {
    const csrf = getCookie(CSRF_COOKIE)
    if (csrf) headers.set(CSRF_HEADER, csrf)
    const expected = expectedHouseholdHeader()
    if (expected !== null) headers.set(EXPECTED_HOUSEHOLD_HEADER, expected)
  }

  let body: BodyInit | undefined
  if (options.body instanceof FormData) {
    body = options.body
  } else if (options.body !== undefined) {
    headers.set('Content-Type', 'application/json')
    body = JSON.stringify(options.body)
  }

  let url = path
  if (options.query) {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(options.query)) {
      if (value !== undefined) params.set(key, String(value))
    }
    const qs = params.toString()
    if (qs) url += `?${qs}`
  }

  const response = await fetch(url, {
    method,
    headers,
    body,
    credentials: 'same-origin',
    signal: options.signal,
  })

  // The page is on its way out (a switch, a sign-out, a reload): nothing
  // more may render, so no answer settles.
  if (isLeaving()) return new Promise<T>(() => {})
  if (!response.ok) {
    const { detail, body } = await readError(response)
    if (isHouseholdChanged(response.status, body)) {
      if (followHouseholdChange()) return new Promise<T>(() => {})
      throw new ApiError(409, STALE_TAB_DETAIL, body)
    }
    throw new ApiError(response.status, detail, body)
  }
  let household = checkHousehold(response)
  if (household === 'switching') {
    // This tab is switching: wait for the switch to end. After a success the
    // page is leaving; after a refusal, the answer is checked again.
    await switchEnded()
    household = isLeaving() ? 'hold' : checkHousehold(response)
  }
  // Never hand another household's data to a store or the screen.
  if (household === 'hold' || household === 'switching') return new Promise<T>(() => {})
  if (household === 'stale') throw new ApiError(409, STALE_TAB_DETAIL)
  if (response.status === 204) {
    return undefined as T
  }
  // A 202 may carry nothing (signup, resend, forgot password: "accepted").
  if (response.status === 202 && response.headers?.get('Content-Type')?.includes('json') !== true) {
    return undefined as T
  }
  return (await response.json()) as T
}

/**
 * A validation error's list (`[{loc, msg}, ...]`, the shape a 422 from request
 * validation carries) as words a person can read: "Email: field required."
 * per item. Empty when no item carries a message. The list itself stays on
 * `ApiError.body` for a form that wants to place each item on its field.
 */
export function validationSentence(items: unknown[]): string {
  const parts: string[] = []
  for (const item of items) {
    if (!item || typeof item !== 'object') continue
    const { loc, msg } = item as { loc?: unknown; msg?: unknown }
    if (typeof msg !== 'string' || !msg.trim()) continue
    const words = msg.trim().replace(/^Value error,\s*/i, '').replace(/\.$/, '')
    const field = Array.isArray(loc) && loc.length > 1 ? loc.at(-1) : undefined
    if (typeof field === 'string' && field) {
      const label = field.replace(/_/g, ' ')
      parts.push(`${label[0]!.toUpperCase()}${label.slice(1)}: ${words[0]!.toLowerCase()}${words.slice(1)}.`)
    } else {
      parts.push(`${words}.`)
    }
  }
  return parts.join(' ')
}

/**
 * Read an error response once, returning both the normalised `detail` string
 * and the full parsed JSON body (when it was a JSON object) so callers can read
 * endpoint-specific conflict fields off `ApiError.body`.
 */
async function readError(
  response: Response,
): Promise<{ detail: string; body: Record<string, unknown> | null }> {
  let body: Record<string, unknown> | null = null
  let detail = ''
  try {
    const data: unknown = await response.json()
    if (data && typeof data === 'object') {
      body = data as Record<string, unknown>
      if ('detail' in body) {
        const raw = body.detail
        if (typeof raw === 'string') return { detail: raw, body }
        if (Array.isArray(raw)) detail = validationSentence(raw)
        else detail = JSON.stringify(raw)
      }
    }
  } catch {
    // not JSON: the status text below
  }
  return { detail: detail || response.statusText || `HTTP ${response.status}`, body }
}
