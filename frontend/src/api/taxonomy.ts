/**
 * Typed API for the taxonomy list endpoints (docs/api.md §1.8.2):
 * kinds, senders, and tags with document counts. These feed the list
 * view's filter options and the detail view's edit inputs.
 */

import { apiFetch } from './client'

export interface KindOption {
  slug: string
  name: string
  document_count: number
  /** What the household says belongs under the kind; the AI reads it. */
  hint: string | null
}

export interface SenderOption {
  id: number
  name: string
  document_count: number
  colour: string | null
}

export interface RecipientOption {
  id: number
  name: string
  document_count: number
}

export interface TagOption {
  slug: string
  name: string
  document_count: number
}

/** A kind as returned by POST /api/kinds (created or deduped existing). */
export interface CreatedKind {
  slug: string
  name: string
  hint: string | null
}

/** GET /api/kinds — the household's kinds (the seeded set less any deleted, plus any created), ordered by slug. */
export function listKinds(signal?: AbortSignal): Promise<KindOption[]> {
  return apiFetch<KindOption[]>('/api/kinds', { signal })
}

/**
 * POST /api/kinds — create a document kind from a display name.
 *
 * The backend slugifies + sentence-cases the name, dedupes an exact match
 * (returning the existing kind), and rejects a near-duplicate with a 409 whose
 * body carries `existing_slug`/`existing_name` (read off `ApiError.body`).
 * `hint` is optional: what belongs under the kind, for the AI to read. A kind
 * that already exists keeps the hint it has.
 */
export function createKind(name: string, hint?: string): Promise<CreatedKind> {
  const body: { name: string; hint?: string } = { name }
  if (hint !== undefined) body.hint = hint
  return apiFetch<CreatedKind>('/api/kinds', { method: 'POST', body })
}

/** GET /api/senders — all known senders, ordered by name. */
export function listSenders(signal?: AbortSignal): Promise<SenderOption[]> {
  return apiFetch<SenderOption[]>('/api/senders', { signal })
}

/** GET /api/recipients — all known recipients, ordered by name. */
export function listRecipients(signal?: AbortSignal): Promise<RecipientOption[]> {
  return apiFetch<RecipientOption[]>('/api/recipients', { signal })
}

/** GET /api/tags — all tags, ordered by name. */
export function listTags(signal?: AbortSignal): Promise<TagOption[]> {
  return apiFetch<TagOption[]>('/api/tags', { signal })
}

/**
 * PATCH /api/senders/{id} — set or clear a sender's chart colour, and nothing
 * else: a sender's name comes from ingested documents and renaming one is an
 * admin taxonomy operation with its own merge semantics. `null` clears the
 * override; not calling this leaves it alone (see `setValueColour`).
 */
export function setSenderColour(id: number, colour: string | null): Promise<SenderOption> {
  return apiFetch<SenderOption>(`/api/senders/${id}`, { method: 'PATCH', body: { colour } })
}
