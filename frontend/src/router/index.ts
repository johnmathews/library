import {
  createRouter,
  createWebHistory,
  stringifyQuery,
  type RouteLocationNormalized,
  type RouteRecordRaw,
} from 'vue-router'
import DocumentListView from '../views/DocumentListView.vue'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { safeRedirect } from '@/utils/hardNavigate'
import { keepInviteToken, tokenFromHash } from '@/utils/inviteToken'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'documents',
    component: DocumentListView,
  },
  {
    path: '/documents/:id',
    name: 'document-detail',
    component: () => import('../views/DocumentDetailView.vue'),
  },
  {
    // GOV.UK pattern: destructive actions get a confirmation PAGE with its
    // own URL (back-button friendly), never a JS-only modal.
    path: '/documents/:id/delete',
    name: 'document-delete',
    component: () => import('../views/DocumentDeleteView.vue'),
    // Deleting is a write a viewer may not make: see `authGuard`.
    meta: { writerOnly: true },
  },
  {
    path: '/deleted',
    name: 'documents-deleted',
    component: () => import('../views/RecentlyDeletedView.vue'),
  },
  {
    // Hold-for-review queue: emails the ingest pipeline held instead of filing.
    path: '/held-emails',
    name: 'held-emails',
    component: () => import('../views/HeldEmailsView.vue'),
  },
  {
    path: '/upload',
    name: 'upload',
    component: () => import('../views/UploadView.vue'),
    // Only adds documents, which a viewer may not: see `authGuard`.
    meta: { writerOnly: true },
  },
  {
    path: '/notes/new',
    name: 'note-new',
    component: () => import('../views/NewNoteView.vue'),
    meta: { writerOnly: true },
  },
  {
    // The three Ask routes fill the screen under the 4rem header
    // (`meta.fullHeight`), so the demo banner stays off them (DemoBanner).
    path: '/ask',
    name: 'ask',
    component: () => import('../views/AskView.vue'),
    meta: { fullHeight: true },
  },
  {
    // A fresh conversation (mobile: the chat screen with the empty state). Must
    // be declared before the numeric `:threadId` route; the digit constraint on
    // that route means `new` can never be swallowed as a thread id.
    path: '/ask/new',
    name: 'ask-new',
    component: () => import('../views/AskView.vue'),
    meta: { fullHeight: true },
  },
  {
    path: '/ask/:threadId(\\d+)',
    name: 'ask-thread',
    component: () => import('../views/AskView.vue'),
    meta: { fullHeight: true },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('../views/SettingsView.vue'),
  },
  {
    // The facet vocabulary: the closed set every chart splits by, plus the
    // split colours. Every role may open it; the server lets a member create
    // and a household admin curate, and the page hides each control from a
    // role that cannot use it (docs/facets.md §8, frontend.md "Roles").
    path: '/vocabulary',
    name: 'vocabulary',
    component: () => import('../views/VocabularyView.vue'),
  },
  {
    // GOV.UK pattern, as on document-delete: a destructive, irreversible action
    // gets a confirmation PAGE with its own URL, never a modal.
    path: '/vocabulary/:facetKey/:valueKey/merge',
    name: 'vocabulary-merge',
    component: () => import('../views/vocabulary/ValueMergeView.vue'),
  },
  {
    path: '/jobs',
    name: 'jobs',
    component: () => import('../views/JobsView.vue'),
  },
  {
    path: '/charts',
    name: 'charts',
    component: () => import('../views/SpendingBoardView.vue'),
  },
  {
    // Digit-constrained as convention, matching `/ask/:threadId(\d+)` above;
    // no other `/charts/*` route remains to collide with.
    // router/__tests__/spending-routes.spec.ts pins the resolution.
    path: '/charts/:chartId(\\d+)',
    name: 'spending-workspace',
    component: () => import('../views/SpendingWorkspaceView.vue'),
  },
  {
    path: '/projects',
    name: 'projects',
    component: () => import('../views/ProjectsListView.vue'),
  },
  {
    path: '/matters',
    name: 'matters',
    component: () => import('../views/MattersListView.vue'),
  },
  {
    path: '/saved-views',
    name: 'saved-views',
    component: () => import('../views/SavedViewsView.vue'),
  },
  {
    path: '/admin',
    name: 'admin',
    component: () => import('../views/AdminView.vue'),
    // The operator's: it runs the server, not a household. An operator
    // in no household still reaches it.
    meta: { operatorOnly: true },
  },
  {
    // The household this session works in: members, invites, AI usage, email
    // triage, taxonomy, export and delete. Each role sees the tabs it may use.
    path: '/household',
    name: 'household',
    component: () => import('../views/HouseholdSettingsView.vue'),
  },
  {
    // OAuth consent for MCP clients (claude.ai, ChatGPT, Claude Code), reached
    // from /mcp/authorize with ?request=<id>. NOT public: the guard sends a
    // signed-out visitor to /login and back with the query intact. `bare`
    // renders it without the app shell, like /login (App.vue). `notForDemo`:
    // a demo account cannot approve an app (the server refuses it too).
    path: '/oauth/consent',
    name: 'oauth-consent',
    component: () => import('../views/OAuthConsentView.vue'),
    meta: { bare: true, ownHouseholdChoice: true, notForDemo: true },
  },
  {
    // A user in several households whose session has not chosen one: every
    // household route answers 409 until they do (docs/api.md §1.9.5). The
    // guard sends them here with `?redirect=`; picking one reloads there.
    path: '/households/choose',
    name: 'choose-household',
    component: () => import('../views/ChooseHouseholdView.vue'),
    meta: { bare: true, ownHouseholdChoice: true },
  },
  {
    // A signed-in person in no household: create one, or wait for an invite.
    // The guard sends them here; someone in a household is sent on, and so is
    // a demo account (`notForDemo`), which may not own a household.
    path: '/households/new',
    name: 'new-household',
    component: () => import('../views/NewHouseholdView.vue'),
    meta: { bare: true, ownHouseholdChoice: true, notForDemo: true },
  },
  {
    // An invite link, `/invite#token=...` (docs/api.md §1.26.3): the token is
    // in the fragment, which no server sees. Signed out, the guard keeps the
    // token in this tab's sessionStorage through sign-in, never in the URL.
    // Open to a person in no household: it is how they join one. Not to a
    // demo account (`notForDemo`), whose only household is the demo's.
    path: '/invite',
    name: 'invite',
    component: () => import('../views/InviteView.vue'),
    meta: { bare: true, ownHouseholdChoice: true, notForDemo: true },
  },
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/LoginView.vue'),
    meta: { public: true },
  },
  // The account pages (docs/api.md §1.9). Public, on the sign-in card. A mail's
  // link carries its token in the fragment (#token=...), which no server
  // sees; the guard never moves it. Signup shows only while the server has
  // it on (`GET /api/auth/signup/config`).
  {
    path: '/signup',
    name: 'signup',
    component: () => import('../views/SignupView.vue'),
    meta: { public: true },
  },
  {
    path: '/verify-email',
    name: 'verify-email',
    component: () => import('../views/VerifyEmailView.vue'),
    meta: { public: true },
  },
  {
    path: '/forgot-password',
    name: 'forgot-password',
    component: () => import('../views/ForgotPasswordView.vue'),
    meta: { public: true },
  },
  {
    path: '/reset-password',
    name: 'reset-password',
    component: () => import('../views/ResetPasswordView.vue'),
    meta: { public: true },
  },
  {
    path: '/terms',
    name: 'terms',
    component: () => import('../views/LegalView.vue'),
    props: { kind: 'terms' },
    meta: { public: true },
  },
  {
    path: '/privacy',
    name: 'privacy',
    component: () => import('../views/LegalView.vue'),
    props: { kind: 'privacy' },
    meta: { public: true },
  },
]

/** Public pages a signed-in person has no business on. */
const SIGNED_OUT_ONLY = new Set(['login', 'signup', 'forgot-password'])

/**
 * Authentication guard: every non-public route requires a session. The
 * auth store caches GET /api/auth/me, so this costs one request per page
 * load. Unauthenticated users are sent to /login with the original target
 * preserved in the `redirect` query parameter.
 */
export async function authGuard(to: RouteLocationNormalized) {
  const auth = useAuthStore()
  const user = await auth.ensureLoaded()

  if (to.meta.public) {
    // A signed-in person has no business signing in, up, or resetting.
    if (user && SIGNED_OUT_ONLY.has(String(to.name))) return { name: 'documents' }
    return true
  }
  if (!user) {
    // An invite's token must stay out of the query string (utils/inviteToken).
    if (to.name === 'invite') {
      const token = tokenFromHash(to.hash)
      if (token) keepInviteToken(token)
      return { name: 'login', query: { redirect: '/invite' } }
    }
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  if (to.query.household !== undefined) {
    return followHouseholdLink(to, user.active_household?.id ?? null)
  }
  if (to.name === 'choose-household' && user.active_household) {
    return safeRedirect(to.query.redirect)
  }
  if (to.name === 'new-household' && user.active_household) {
    return { name: 'documents' }
  }
  const operatorRoute = Boolean(to.meta.operatorOnly)
  if (operatorRoute && !auth.isOperator) {
    return { name: 'documents' }
  }
  // A page that only writes (adding or deleting a document) is no use to a
  // viewer, whom the server refuses; no link offers it to them either.
  if (to.meta.writerOnly && user.active_household && !auth.canWrite) {
    return { name: 'documents' }
  }
  // Creating or joining a household and approving an app are no use to a
  // public-demo account, whom the server refuses (docs/frontend.md "Demo
  // accounts"). Only with a household to land in: one without (never seen,
  // the reset deletes demo accounts first) falls through to the pages below
  // rather than bouncing between them and the dashboard.
  if (to.meta.notForDemo && user.active_household && auth.isDemo) {
    return { name: 'documents' }
  }
  // `null`, not absent: an older server that does not name a household
  // leaves the field out, and nothing changes for it.
  // The operator's own pages work in no household, so they skip this.
  if (user.active_household === null && !to.meta.ownHouseholdChoice && !operatorRoute) {
    const households = await auth.membershipsOnce()
    if (households.length) {
      return { name: 'choose-household', query: { redirect: to.fullPath } }
    }
    return { name: 'new-household' }
  }
  return true
}

/**
 * A `?household=<id>` link: switch to that household, then load the same page
 * without the parameter as a fresh page (D13). The household already in use,
 * a malformed id or one the user is not a member of only drops the parameter.
 */
async function followHouseholdLink(to: RouteLocationNormalized, activeId: number | null) {
  const { household: raw, ...rest } = to.query
  const query = stringifyQuery(rest)
  // `safeRedirect`: a path such as `//example.com` would leave the site.
  const target = safeRedirect(`${to.path}${query ? `?${query}` : ''}${to.hash}`)
  const id = typeof raw === 'string' && /^[1-9][0-9]*$/.test(raw) ? Number(raw) : null
  if (id === null || id === activeId) {
    return { path: to.path, query: rest, hash: to.hash, replace: true }
  }
  try {
    await useAuthStore().switchHousehold(id, target)
    return false // the page is reloading
  } catch (error: unknown) {
    if (!(error instanceof ApiError)) throw error
    return { path: to.path, query: rest, hash: to.hash, replace: true }
  }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
})

router.beforeEach(authGuard)

export default router
