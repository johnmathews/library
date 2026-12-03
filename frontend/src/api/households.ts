/**
 * The households the signed-in user belongs to (docs/api.md §1.26).
 *
 * These routes work in no household, like `/api/auth`, so they answer
 * whichever household the session has chosen, or none.
 */
import { apiFetch } from './client'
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
