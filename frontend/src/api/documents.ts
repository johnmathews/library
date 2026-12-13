/**
 * Typed API for documents and jobs (docs/api.md §1.2–1.8).
 *
 * Types mirror the backend Pydantic schemas in src/library/schemas.py.
 * Dates and datetimes travel as ISO strings; `amount_total` is a decimal
 * string to preserve precision.
 */

import {
  ApiError,
  apiFetch,
  getCookie,
  CSRF_COOKIE,
  CSRF_HEADER,
  EXPECTED_HOUSEHOLD_HEADER,
  STALE_TAB_DETAIL,
  expectedHouseholdHeader,
  followHouseholdChange,
  isHouseholdChanged,
} from './client'
import { facetQueryParams } from './facets'

export type DocumentLanguage = 'nld' | 'eng' | 'mixed' | 'unknown'
export type DocumentStatus = 'received' | 'ocr' | 'extract' | 'indexed' | 'failed'
export type DocumentSource = 'upload' | 'consume' | 'email' | 'api' | 'mcp' | 'import' | 'note'
export type ReviewStatus = 'verified' | 'needs_review' | 'unreviewed'

export interface KindRef {
  slug: string
  name: string
}

export interface SenderRef {
  id: number
  name: string
}

export interface RecipientRef {
  id: number
  name: string
}

export interface TagRef {
  slug: string
  name: string
}

export interface ProjectRef {
  slug: string
  name: string
}

export interface MatterRef {
  slug: string
  name: string
}

export interface IngestionEvent {
  event: string
  detail: Record<string, unknown>
  created_at: string
}

/**
 * Compact validation finding carried on list rows (and the base of the fuller
 * detail `ValidationFinding`). Explains *why* a document needs review.
 */
export interface ValidationFindingSummary {
  rule: string
  /**
   * Storage field name (e.g. `document_date`, `amount_total`), or null for
   * document-level rules (`ocr_confidence_gate`, `empty_extraction`, …).
   */
  field: string | null
  message: string
}

/** One row of GET /api/documents. */
export interface DocumentListItem {
  id: number
  title: string | null
  summary: string | null
  kind: KindRef | null
  sender: SenderRef | null
  recipient: RecipientRef | null
  tags: TagRef[]
  projects: ProjectRef[]
  matters: MatterRef[]
  document_date: string | null
  due_date: string | null
  expiry_date: string | null
  language: DocumentLanguage
  status: DocumentStatus
  mime_type: string
  page_count: number | null
  /** Library ingest time ("Date added to library"). Always present. */
  created_at: string
  /** Last metadata edit ("Last edited"). Always present. */
  updated_at: string
  has_searchable_pdf: boolean
  has_thumbnail: boolean
  amount_total: string | null
  currency: string | null
  review_status: ReviewStatus
  /**
   * Compact reasons a document needs review (populated only when
   * review_status is `needs_review`; `[]` otherwise). See {@link resolveReviewReason}.
   */
  review_findings: ValidationFindingSummary[]
  /**
   * Only non-null with `?q=`. ts_headline fragments with <b>/</b> markers
   * over raw (NOT HTML-escaped) OCR text — render via `renderSnippet`,
   * never as-is.
   */
  snippet?: string | null
  rank?: number | null
}

/** Paginated body of GET /api/documents. */
export interface DocumentListResponse {
  items: DocumentListItem[]
  total: number
  limit: number
  offset: number
}

/**
 * One row of GET /api/documents/deleted: a normal list item plus the
 * soft-delete lifecycle fields. `deleted_at`/`purge_at` are ISO datetimes;
 * `days_remaining` counts down to the automatic permanent purge.
 */
export interface DeletedDocumentItem extends DocumentListItem {
  deleted_at: string
  purge_at: string
  days_remaining: number
}

/** Paginated body of GET /api/documents/deleted (adds the retention window). */
export interface DeletedDocumentListResponse {
  items: DeletedDocumentItem[]
  total: number
  limit: number
  offset: number
  retention_days: number
}

/** One finding from the extraction validation step (detail: adds severity). */
export interface ValidationFinding extends ValidationFindingSummary {
  severity: 'warn' | 'error'
}

/** A finding a person resolved: accepted as right while the field keeps the
 * value it had then. It is no longer in `findings`. */
export interface FindingResolution {
  rule: string
  field: string | null
  /** The field's value when it was resolved; null for a document-level finding. */
  value: string | null
  resolved_at: string
  /** The user who resolved it. */
  resolved_by: number | null
}

/** Structured output from the validation step attached to a document. */
export interface ValidationResult {
  /** The open findings: what still needs review. */
  findings: ValidationFinding[]
  /** The findings a person resolved (absent on documents validated before
   * resolutions existed). */
  resolved?: FindingResolution[]
}

/** One comment on a document (backend `CommentOut`). */
export interface DocumentComment {
  id: number
  document_id: number
  author_id: number | null
  body: string
  created_at: string
}

/** Body of GET /api/documents/{id}. */
export interface DocumentDetail extends DocumentListItem {
  /** Human-readable topic phrases extracted for general/reference docs. */
  topics: string[]
  /**
   * When the document was soft-deleted, or null if live. Non-null only when
   * fetched with `includeDeleted` (the Recently-Deleted read path).
   */
  deleted_at: string | null
  ocr_text: string | null
  ocr_confidence: number | null
  due_date: string | null
  expiry_date: string | null
  /** Last time the document was edited; bumps on any change, including tags/projects. */
  updated_at: string
  source: DocumentSource
  original_filename: string | null
  sha256: string
  extraction: Record<string, unknown> | null
  validation: ValidationResult | null
  user_edited_fields: string[]
  events: IngestionEvent[]
  comments: DocumentComment[]
}

/** Query parameters of GET /api/documents — all filters AND-compose. */
export interface DocumentFilters {
  q?: string
  kind?: string
  sender_id?: number
  recipient_id?: number
  /** Repeatable: a document in any of these project slugs matches (OR). */
  project?: string[]
  /** Repeatable: a document in any of these matter slugs matches (OR). */
  matter?: string[]
  /** Repeatable: every slug must match (AND). */
  tag?: string[]
  /** `facet=key:value`; every entry must match (AND) — see docs/facets.md. */
  facet?: Record<string, string>
  language?: DocumentLanguage
  status?: DocumentStatus
  date_from?: string
  date_to?: string
  source?: DocumentSource
  review_status?: ReviewStatus
  /** Non-search order field; ignored by the backend when `q` is set. */
  sort?: 'document_date' | 'added_date'
  /** Direction for `sort`; ignored when `q` is set. */
  direction?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

/**
 * PATCH /api/documents/{id} body. Only fields present in the object are
 * changed; `null` clears nullable fields; `tags` is a full-replacement
 * slug list (`[]` clears). Edit one field per request — the backend
 * locks every field it sees against re-extraction (docs/api.md §1.5).
 */
export interface DocumentUpdate {
  title?: string | null
  summary?: string | null
  document_date?: string | null
  kind_slug?: string | null
  /** Sender name; upserted case-insensitively. */
  sender?: string | null
  /** Recipient name; upserted case-insensitively. */
  recipient?: string | null
  tags?: string[]
  /**
   * Full-replacement list of project names-or-slugs (`[]` clears). Unknown
   * names are upserted by the backend, so free text creates a new project.
   */
  projects?: string[]
  /**
   * Full-replacement list of matter names-or-slugs (`[]` clears). Unknown
   * names are upserted by the backend, so free text creates a new matter.
   * Editing here flags the field user-edited (stops auto-classification).
   */
  matters?: string[]
  language?: DocumentLanguage
  /** Decimal as string to preserve precision. */
  amount_total?: string | null
  currency?: string | null
  due_date?: string | null
  expiry_date?: string | null
}

/** 202 body of POST /api/documents/{id}/extract. */
export interface ExtractionQueued {
  queued: boolean
  job_id: number
}

/** Body of POST /api/documents (201 created, 200 duplicate). */
export interface UploadResult {
  id: number
  sha256: string
  status: DocumentStatus
  duplicate: boolean
}

/**
 * One entry of GET /api/jobs: a Procrastinate job enriched with the pipeline
 * state of the document it processes. The `document_*` / cost fields are null
 * for jobs without a document (e.g. the periodic email poll) or whose document
 * has since been deleted.
 */
export interface JobInfo {
  id: number
  status: string
  task_name: string
  attempts: number
  scheduled_at: string | null
  started_at: string | null
  finished_at: string | null
  document_id: number | null
  active: boolean
  document_title: string | null
  document_status: string | null
  error: string | null
  cost_usd: number | null
  tokens: number | null
}

export const DOCUMENT_LANGUAGES: readonly { value: DocumentLanguage; text: string }[] = [
  { value: 'nld', text: 'Dutch' },
  { value: 'eng', text: 'English' },
  { value: 'mixed', text: 'Mixed' },
  { value: 'unknown', text: 'Unknown' },
] as const

export const DOCUMENT_STATUSES: readonly { value: DocumentStatus; text: string }[] = [
  { value: 'received', text: 'Received' },
  { value: 'ocr', text: 'OCR' },
  { value: 'extract', text: 'Extracting' },
  { value: 'indexed', text: 'Indexed' },
  { value: 'failed', text: 'Failed' },
] as const

/**
 * Serialise filters to a query string. Built by hand (not apiFetch's
 * `query` option) because `tag`, `project`, `matter` and `facet` repeat:
 * ?tag=a&tag=b ANDs both; ?project=a&project=b and ?matter=a&matter=b OR
 * both; ?facet=k:v&facet=k2:v2 ANDs across keys (docs/facets.md).
 */
export function documentQueryString(filters: DocumentFilters): string {
  const params = new URLSearchParams()
  const { tag, project, matter, facet, ...scalars } = filters
  for (const [key, value] of Object.entries(scalars)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  for (const slug of tag ?? []) params.append('tag', slug)
  for (const slug of project ?? []) params.append('project', slug)
  for (const slug of matter ?? []) params.append('matter', slug)
  for (const [key, value] of facetQueryParams(facet ?? {})) params.append(key, value)
  return params.toString()
}

/** GET /api/documents — list, filter, full-text search. */
export function listDocuments(
  filters: DocumentFilters = {},
  signal?: AbortSignal,
): Promise<DocumentListResponse> {
  const qs = documentQueryString(filters)
  return apiFetch<DocumentListResponse>(`/api/documents${qs ? `?${qs}` : ''}`, { signal })
}

/**
 * GET /api/documents/{id} — full detail.
 *
 * `includeDeleted` opts into fetching a soft-deleted document (returns it with
 * `deleted_at` set instead of 404ing) so the Recently-Deleted view can open a
 * trashed document read-only. Off by default, matching every other read path.
 */
export function getDocument(
  id: number,
  opts: { includeDeleted?: boolean; signal?: AbortSignal } = {},
): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}`, {
    query: opts.includeDeleted ? { include_deleted: true } : undefined,
    signal: opts.signal,
  })
}

/** PATCH /api/documents/{id} — partial metadata edit; returns the new detail. */
export function updateDocument(id: number, patch: DocumentUpdate): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}`, { method: 'PATCH', body: patch })
}

/** DELETE /api/documents/{id} — soft delete (204). */
export function deleteDocument(id: number): Promise<void> {
  return apiFetch<void>(`/api/documents/${id}`, { method: 'DELETE' })
}

/**
 * GET /api/documents/deleted — the "Recently Deleted" holding area: soft-deleted
 * documents awaiting permanent purge, each carrying its deletion lifecycle.
 */
export function listDeletedDocuments(
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<DeletedDocumentListResponse> {
  return apiFetch<DeletedDocumentListResponse>('/api/documents/deleted', {
    query: { limit: params.limit, offset: params.offset },
    signal,
  })
}

/** POST /api/documents/{id}/restore — undo a soft delete; returns the detail. */
export function restoreDocument(id: number): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}/restore`, { method: 'POST' })
}

/**
 * DELETE /api/documents/{id}/permanent — hard-delete a soft-deleted document
 * (204). Only valid for a document currently in the trash; the row and its
 * files are removed for good. 404s a live or unknown document.
 */
export function permanentlyDeleteDocument(id: number): Promise<void> {
  return apiFetch<void>(`/api/documents/${id}/permanent`, { method: 'DELETE' })
}

/** POST /api/documents/{id}/extract — queue metadata re-extraction (202). */
export function requestExtraction(id: number): Promise<ExtractionQueued> {
  return apiFetch<ExtractionQueued>(`/api/documents/${id}/extract`, { method: 'POST' })
}

/** POST /api/documents/{id}/verify — mark document as verified; returns updated detail. */
export function verifyDocument(id: number): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}/verify`, { method: 'POST' })
}

/** POST /api/documents/{id}/findings/resolve — mark one open finding resolved
 * (the value is right). The document is verified once none are left open. */
export function resolveFinding(
  id: number,
  finding: { rule: string; field: string | null },
): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}/findings/resolve`, {
    method: 'POST',
    body: { rule: finding.rule, field: finding.field },
  })
}

/** POST /api/documents/{id}/findings/reopen — undo: forget every resolution and
 * put the document back in review if its findings still fire. */
export function reopenReview(id: number): Promise<DocumentDetail> {
  return apiFetch<DocumentDetail>(`/api/documents/${id}/findings/reopen`, { method: 'POST' })
}

/** GET /api/documents/{id}/comments — a document's comments. */
export function listComments(documentId: number, signal?: AbortSignal): Promise<DocumentComment[]> {
  return apiFetch<DocumentComment[]>(`/api/documents/${documentId}/comments`, { signal })
}

/** POST /api/documents/{id}/comments — add a comment (201); returns the created comment. */
export function createComment(documentId: number, body: string): Promise<DocumentComment> {
  return apiFetch<DocumentComment>(`/api/documents/${documentId}/comments`, {
    method: 'POST',
    body: { body },
  })
}

/** PATCH /api/documents/{id}/comments/{cid} — edit a comment's body; returns the updated comment. */
export function updateComment(
  documentId: number,
  commentId: number,
  body: string,
): Promise<DocumentComment> {
  return apiFetch<DocumentComment>(`/api/documents/${documentId}/comments/${commentId}`, {
    method: 'PATCH',
    body: { body },
  })
}

/** DELETE /api/documents/{id}/comments/{cid} — remove a comment (204). */
export function deleteComment(documentId: number, commentId: number): Promise<void> {
  return apiFetch<void>(`/api/documents/${documentId}/comments/${commentId}`, {
    method: 'DELETE',
  })
}

/** Options for {@link listJobs}. All optional; an empty call is the default view. */
export interface ListJobsOptions {
  limit?: number
  /** Include document-less system/periodic rows (the email poll) that succeeded. */
  includeSystem?: boolean
  /**
   * History mode: every job for this one document (uncollapsed), newest first,
   * so a document's full processing history can be traced. System rows are not
   * relevant in this mode.
   */
  documentId?: number
  /** Fully-qualified task name to filter to (implies system rows are shown). */
  taskName?: string
}

/**
 * GET /api/jobs — recent background jobs, newest first. Document-less
 * system/periodic jobs (the email poll) are hidden unless they failed or are
 * running; pass `includeSystem` to list them all. `documentId` switches to
 * uncollapsed history mode; `taskName` filters to one task type.
 */
export function listJobs(options: ListJobsOptions = {}): Promise<JobInfo[]> {
  const { limit, includeSystem = false, documentId, taskName } = options
  return apiFetch<JobInfo[]>('/api/jobs', {
    query: {
      limit,
      include_system: includeSystem || undefined,
      document_id: documentId,
      task_name: taskName,
    },
  })
}

/** GET /api/jobs/task-names — distinct task names, for the task-type filter. */
export function listJobTaskNames(): Promise<string[]> {
  return apiFetch<string[]>('/api/jobs/task-names')
}

/** One page returned by GET /api/documents/{id}/markdown. */
export interface DocumentMarkdownPage {
  page_number: number
  markdown: string
}

/** Body of GET /api/documents/{id}/markdown. */
export interface DocumentMarkdownResponse {
  page_count: number
  pages: DocumentMarkdownPage[]
}

/**
 * GET /api/documents/{id}/markdown — assembled per-page markdown.
 *
 * `includeDeleted` renders a soft-deleted document's text (for the read-only
 * Recently-Deleted detail view); off by default, matching `getDocument`.
 */
export function fetchDocumentMarkdown(
  id: number,
  opts: { includeDeleted?: boolean } = {},
): Promise<DocumentMarkdownResponse> {
  return apiFetch<DocumentMarkdownResponse>(`/api/documents/${id}/markdown`, {
    query: opts.includeDeleted ? { include_deleted: true } : undefined,
  })
}

/**
 * Options for the file URL helpers. `inline: true` appends
 * `?disposition=inline` so the browser renders the file (detail-page
 * iframe/img previews); the default is the backend's
 * `Content-Disposition: attachment`, which downloads — an attachment
 * response inside an iframe/img shows nothing and triggers a download.
 * `includeDeleted: true` appends `include_deleted=true` so a soft-deleted
 * document's preview/download still resolves in the read-only trash view.
 */
export interface FileUrlOptions {
  inline?: boolean
  includeDeleted?: boolean
}

function fileUrl(path: string, options?: FileUrlOptions): string {
  const params = new URLSearchParams()
  if (options?.inline) params.set('disposition', 'inline')
  if (options?.includeDeleted) params.set('include_deleted', 'true')
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

/** URL of a document's first-page thumbnail (404 until generated). */
export function thumbnailUrl(id: number, options?: FileUrlOptions): string {
  return fileUrl(`/api/documents/${id}/thumbnail`, options)
}

/** URL of the stored original (attachment by default; see FileUrlOptions). */
export function originalUrl(id: number, options?: FileUrlOptions): string {
  return fileUrl(`/api/documents/${id}/original`, options)
}

/** URL of the OCR searchable PDF (404 when the document has none). */
export function searchablePdfUrl(id: number, options?: FileUrlOptions): string {
  return fileUrl(`/api/documents/${id}/searchable.pdf`, options)
}

/**
 * POST /api/documents — multipart upload via XMLHttpRequest so the caller
 * gets upload progress (fetch has no upload progress events).
 *
 * Resolves for 201 (new) and 200 (`duplicate: true`, the body points at
 * the existing document). Rejects with `ApiError` for everything else —
 * 409 deleted duplicate, 413 too large, 415 unsupported type — and with
 * `ApiError(0, …)` on network failure.
 */
export function uploadDocument(
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<UploadResult> {
  return new Promise<UploadResult>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/documents')
    xhr.setRequestHeader('Accept', 'application/json')
    const csrf = getCookie(CSRF_COOKIE)
    if (csrf) xhr.setRequestHeader(CSRF_HEADER, csrf)
    // C3: never upload into a household this page does not show.
    const expected = expectedHouseholdHeader()
    if (expected !== null) xhr.setRequestHeader(EXPECTED_HOUSEHOLD_HEADER, expected)

    xhr.upload.addEventListener('progress', (event: ProgressEvent) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total)
    })
    xhr.addEventListener('load', () => {
      if (xhr.status === 200 || xhr.status === 201) {
        onProgress?.(1)
        resolve(JSON.parse(xhr.responseText) as UploadResult)
        return
      }
      const body = parseBody(xhr.responseText)
      if (isHouseholdChanged(xhr.status, body)) {
        if (followHouseholdChange()) return // the page is reloading; nothing settles
        reject(new ApiError(409, STALE_TAB_DETAIL, body))
        return
      }
      reject(new ApiError(xhr.status, parseDetail(xhr.responseText, xhr.status)))
    })
    xhr.addEventListener('error', () => reject(new ApiError(0, 'network error')))
    xhr.addEventListener('abort', () => reject(new ApiError(0, 'upload aborted')))

    const form = new FormData()
    form.append('file', file, file.name)
    xhr.send(form)
  })
}

function parseBody(text: string): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(text)
    return data && typeof data === 'object' ? (data as Record<string, unknown>) : null
  } catch {
    return null
  }
}

function parseDetail(text: string, status: number): string {
  try {
    const data: unknown = JSON.parse(text)
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail: unknown }).detail
      return typeof detail === 'string' ? detail : JSON.stringify(detail)
    }
  } catch {
    // not JSON
  }
  return `HTTP ${status}`
}
