/**
 * Put a signed-in person in the auth store for a component spec: a role in
 * household 1, and whether the account is a public-demo one. Not a spec file
 * itself (vitest collects only `*.spec.ts`).
 */
import { useAuthStore, type HouseholdRole } from '@/stores/auth'

export function signedIn(role: HouseholdRole, options: { isDemo?: boolean } = {}): void {
  useAuthStore().user = {
    id: 1,
    username: options.isDemo ? 'demo-abc' : 'sam',
    display_name: options.isDemo ? 'Demo visitor' : 'Sam Example',
    is_admin: false,
    is_demo: options.isDemo ?? false,
    active_household: { id: 1, name: options.isDemo ? 'Demo library' : 'Home', role },
    preferences: { dashboard_fields: [] },
  }
}
