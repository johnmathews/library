/**
 * The households the signed-in user belongs to (docs/api.md §1.26).
 *
 * These routes work in no household, like `/api/auth`, so they answer
 * whichever household the session has chosen, or none.
 */
import { ApiError, apiFetch } from './client'
import type { HouseholdRole, User } from '@/stores/auth'

/** One row of GET /api/households. */
export interface Membership {
  id: number
  name: string
  role: HouseholdRole
  /** The household this session works in. */
  active: boolean
}

/** Longest household name the API takes (1 to 120 characters). */
export const MAX_HOUSEHOLD_NAME = 120

/** GET /api/households: the user's households, by name. */
export function listHouseholds(): Promise<Membership[]> {
  return apiFetch<Membership[]>('/api/households')
}

/** POST /api/households: a new household, owned by the user. The session does not switch to it. */
export function createHousehold(name: string): Promise<Membership> {
  return apiFetch<Membership>('/api/households', { method: 'POST', body: { name } })
}

/**
 * POST /api/auth/active-household: work in another household from now on.
 * 403 when the user is not a member of it. Callers reload the page next
 * (`useAuthStore().switchHousehold` does).
 */
export function chooseActiveHousehold(householdId: number): Promise<User> {
  return apiFetch<User>('/api/auth/active-household', {
    method: 'POST',
    body: { household_id: householdId },
  })
}

const ROLE_LABELS: Record<HouseholdRole, string> = {
  owner: 'Owner',
  admin: 'Admin',
  member: 'Member',
  viewer: 'Viewer',
}

/** The role as the app shows it: "Owner", "Member". */
export function roleLabel(role: HouseholdRole): string {
  return ROLE_LABELS[role]
}

// ---- The household this session works in (docs/api.md §1.26) ----

/** GET /api/household. */
export interface Household {
  id: number
  name: string
  created_at: string
  /** Your role in it. */
  role: HouseholdRole
}

/** One row of GET /api/household/members, earliest to join first. */
export interface Member {
  user_id: number
  username: string
  display_name: string
  role: HouseholdRole
  joined_at: string
}

/** A pending invite. `token` and `url` come only in the create answer, once. */
export interface Invite {
  id: number
  email: string
  role: HouseholdRole
  created_at: string
  expires_at: string
  invited_by_user_id: number
  token?: string
  url?: string
}

export type ExportStatus = 'pending' | 'running' | 'ready' | 'failed'

/** A household export (§1.26.4). */
export interface HouseholdExport {
  id: number
  status: ExportStatus
  created_at: string
  finished_at: string | null
  expires_at: string | null
  size_bytes: number | null
  error: string | null
}

/** POST /api/invites/preview: nothing of the household but its name. */
export interface InvitePreview {
  household_name: string
  role: HouseholdRole
  expires_at: string
}

/** One feature's spend this month. */
export interface SurfaceSpend {
  surface: string
  calls: number
  settled_usd: number
  reserved_usd: number
}

/** GET /api/household/ai-usage (§1.26.6). Amounts in US dollars, the month in UTC. */
export interface AiUsage {
  household_id: number
  month: string
  cap_usd: number
  cap_is_default: boolean
  settled_usd: number
  reserved_usd: number
  remaining_usd: number
  by_surface: SurfaceSpend[]
}

/** One household of GET /api/admin/ai-usage. `name` is null for an erased household. */
export interface HouseholdSpend {
  household_id: number
  name: string | null
  cap_usd: number
  cap_is_default: boolean
  settled_usd: number
  reserved_usd: number
  remaining_usd: number
}

/** GET /api/admin/ai-usage: the operator's view of the instance. */
export interface AdminAiUsage {
  month: string
  default_cap_usd: number
  households: HouseholdSpend[]
  eval_usd: number
}

/**
 * A household’s storage against its quota (docs/api.md §1.26.9). A limit of `0` is none;
 * `*_is_default` says the limit is the instance's default. `name` comes only
 * in the operator's list, and is null there for an erased household.
 */
export interface HouseholdStorage {
  household_id: number
  name?: string | null
  used_bytes: number
  documents: number
  max_bytes: number
  max_documents: number
  bytes_is_default: boolean
  documents_is_default: boolean
}

/** GET /api/admin/storage: every household's storage, and the defaults. */
export interface AdminStorage {
  default_max_bytes: number
  default_max_documents: number
  households: HouseholdStorage[]
}

/** How many passwords the household's list holds at most, and how long each may be. */
export const MAX_PDF_PASSWORDS = 50
export const MAX_PDF_PASSWORD_LENGTH = 256

export function getHousehold(): Promise<Household> {
  return apiFetch<Household>('/api/household')
}

/** PATCH /api/household: admin and above. */
export function renameHousehold(name: string): Promise<Household> {
  return apiFetch<Household>('/api/household', { method: 'PATCH', body: { name } })
}

export function listMembers(): Promise<Member[]> {
  return apiFetch<Member[]>('/api/household/members')
}

/** 403 when your role may not, 409 for the only owner (§1.26.2). */
export function changeMemberRole(userId: number, role: HouseholdRole): Promise<Member> {
  return apiFetch<Member>(`/api/household/members/${userId}`, { method: 'PATCH', body: { role } })
}

export function removeMember(userId: number): Promise<void> {
  return apiFetch<void>(`/api/household/members/${userId}`, { method: 'DELETE' })
}

/** POST /api/household/leave: `householdId` must be the household this session works in. */
export function leaveHousehold(householdId: number): Promise<void> {
  return apiFetch<void>('/api/household/leave', { method: 'POST', body: { household_id: householdId } })
}

export function listInvites(): Promise<Invite[]> {
  return apiFetch<Invite[]>('/api/household/invites')
}

/** The answer carries `token` and `url`, shown this once. */
export function createInvite(email: string, role: HouseholdRole): Promise<Invite> {
  return apiFetch<Invite>('/api/household/invites', { method: 'POST', body: { email, role } })
}

export function withdrawInvite(id: number): Promise<void> {
  return apiFetch<void>(`/api/household/invites/${id}`, { method: 'DELETE' })
}

/** POST /api/household/export: owners. 409 while one of yours is still running. */
export function startExport(): Promise<HouseholdExport> {
  return apiFetch<HouseholdExport>('/api/household/export', { method: 'POST' })
}

export function listExports(): Promise<HouseholdExport[]> {
  return apiFetch<HouseholdExport[]>('/api/household/exports')
}

export function getExport(id: number): Promise<HouseholdExport> {
  return apiFetch<HouseholdExport>(`/api/household/exports/${id}`)
}

/** A plain link: the browser downloads the zip with the session cookie. */
export function exportDownloadUrl(id: number): string {
  return `/api/household/exports/${id}/download`
}

/** DELETE /api/household with its exact name: owners. 422 when the name does not match. */
export function eraseHousehold(name: string): Promise<{ id: number; erasing_at: string }> {
  return apiFetch<{ id: number; erasing_at: string }>('/api/household', { method: 'DELETE', body: { name } })
}

/** 404 unknown token, 410 used, withdrawn or expired. */
export function previewInvite(token: string): Promise<InvitePreview> {
  return apiFetch<InvitePreview>('/api/invites/preview', { method: 'POST', body: { token } })
}

/** 404, 410 as for the preview, 409 already a member. The session does not switch. */
export function acceptInvite(token: string): Promise<Membership> {
  return apiFetch<Membership>('/api/invites/accept', { method: 'POST', body: { token } })
}

export function getAiUsage(): Promise<AiUsage> {
  return apiFetch<AiUsage>('/api/household/ai-usage')
}

export function getAdminAiUsage(): Promise<AdminAiUsage> {
  return apiFetch<AdminAiUsage>('/api/admin/ai-usage')
}

/** The operator sets a household's monthly cap; `null` puts it back on the default. */
export function setHouseholdAiCap(householdId: number, capUsd: number | null): Promise<HouseholdSpend> {
  return apiFetch<HouseholdSpend>(`/api/admin/households/${householdId}/ai-cap`, {
    method: 'PATCH',
    body: { monthly_ai_cap_usd: capUsd },
  })
}

/** GET /api/household/storage: any member but a viewer. */
export function getHouseholdStorage(): Promise<HouseholdStorage> {
  return apiFetch<HouseholdStorage>('/api/household/storage')
}

/** GET /api/admin/storage: the operator. */
export function getAdminStorage(): Promise<AdminStorage> {
  return apiFetch<AdminStorage>('/api/admin/storage')
}

/**
 * The operator sets a household's limits: `null` puts one back on the
 * default, `0` is no limit. Lowering one below the use removes nothing.
 */
export function setHouseholdStorageQuota(
  householdId: number,
  limits: { storage_quota_bytes: number | null; document_quota: number | null },
): Promise<HouseholdStorage> {
  return apiFetch<HouseholdStorage>(`/api/admin/households/${householdId}/storage-quota`, {
    method: 'PATCH',
    body: { ...limits },
  })
}

/** GET /api/household/pdf-passwords: how many there are (admins); a password is never read back. */
export function getPdfPasswordCount(): Promise<number> {
  return apiFetch<{ count: number }>('/api/household/pdf-passwords').then((r) => r.count)
}

/**
 * PUT /api/household/pdf-passwords: make these the household's whole list, in
 * the order ingest tries them; `[]` clears it. Answers the new count. 503
 * when the server has no `LIBRARY_SECRET_KEY` to store them with.
 */
export function setPdfPasswords(passwords: string[]): Promise<number> {
  return apiFetch<{ count: number }>('/api/household/pdf-passwords', {
    method: 'PUT',
    body: { passwords },
  }).then((r) => r.count)
}

/** Ask and chart drafts answer 429 with this code once the month's AI budget is spent. */
export function budgetExhausted(error: unknown): boolean {
  return error instanceof ApiError && error.body?.code === 'household_ai_budget_exhausted'
}
