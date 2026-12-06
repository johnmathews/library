<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ThemeToggle from './ThemeToggle.vue'
import { AppPopover } from '@/components/app'
import CreateHouseholdDialog from '@/components/households/CreateHouseholdDialog.vue'
import HouseholdList from '@/components/households/HouseholdList.vue'
import { ApiError } from '@/api/client'
import { listHouseholds, type Membership } from '@/api/households'
import { usePageTitle } from '@/composables/usePageTitle'
import { useAuthStore } from '@/stores/auth'
import { useJobsStore } from '@/stores/jobs'

defineProps<{
  sidebarOpen: boolean
}>()

defineEmits<{
  'toggle-sidebar': []
  'open-search': []
}>()

const authStore = useAuthStore()
const jobsStore = useJobsStore()
// The page title lives here now, not at the top of the page body — see
// composables/usePageTitle.ts. Views claim it through PageHeader.
const { pageTitle, pageTitleId } = usePageTitle()
const userMenuOpen = ref(false)
const jobsMenuOpen = ref(false)

// The household part of the user menu (mockup 261203-household-switcher, A).
// Loaded each time the menu opens, so a household made or left in another
// tab shows up. Switching reloads the page (D13), so nothing here is reset.
const households = ref<Membership[]>([])
const householdsFailed = ref(false)
const switching = ref(false)
const switchError = ref('')
const createOpen = ref(false)

async function loadHouseholds(): Promise<void> {
  householdsFailed.value = false
  try {
    households.value = await listHouseholds()
  } catch {
    householdsFailed.value = true
  }
}

watch(userMenuOpen, (open) => {
  if (!open) return
  switchError.value = ''
  void loadHouseholds()
})

async function switchTo(id: number): Promise<void> {
  if (switching.value) return
  switching.value = true
  switchError.value = ''
  try {
    await authStore.switchHousehold(id)
  } catch (error: unknown) {
    switching.value = false
    switchError.value =
      error instanceof ApiError && error.status === 403 && error.detail
        ? error.detail
        : 'Sorry, switching did not work. Try again.'
  }
}

function openCreate(): void {
  userMenuOpen.value = false
  createOpen.value = true
}

const displayName = computed(
  () => authStore.user?.display_name || authStore.user?.username || 'User',
)

const STAGE_LABELS: Record<string, string> = {
  received: 'Received',
  ocr: 'OCR',
  extract: 'Extracting',
  markdown: 'Markdown',
  embed: 'Embedding',
}

function stageLabel(status: string): string {
  return STAGE_LABELS[status] ?? status
}

/** Signing out loads the sign-in page fresh (D13); the store does it. */
async function handleSignOut() {
  userMenuOpen.value = false
  await authStore.logout()
}
</script>

<template>
  <header
    id="app-header"
    class="sticky top-0 before:absolute before:inset-0 before:backdrop-blur-md max-lg:before:bg-panel/90 before:-z-10 z-30 max-lg:shadow-xs lg:before:bg-tile"
  >
    <div class="px-4 sm:px-6 lg:px-8">
      <div
        class="flex items-center justify-between h-16 lg:border-b border-line"
      >
        <!-- Left: hamburger (mobile) + the current page's title.

             The title is the page's one `<h1>`, claimed by the view's
             PageHeader and rendered here rather than at the top of `#app-page`
             (see composables/usePageTitle.ts). `min-w-0` + `truncate` make it
             the element that yields when the bar is tight, so a long title
             never pushes the search/theme/user cluster off a phone. Detail
             views claim no title and this collapses to just the hamburger,
             which is the pre-existing layout. -->
        <div class="flex items-center gap-3 min-w-0">
          <button
            id="header-sidebar-toggle"
            class="shrink-0 text-ink-secondary hover:text-ink-secondary lg:hidden"
            aria-controls="sidebar"
            :aria-expanded="sidebarOpen"
            @click.stop="$emit('toggle-sidebar')"
          >
            <span class="sr-only">Open sidebar</span>
            <svg
              class="w-6 h-6 fill-current"
              viewBox="0 0 24 24"
              xmlns="http://www.w3.org/2000/svg"
            >
              <rect x="4" y="5" width="16" height="2" />
              <rect x="4" y="11" width="16" height="2" />
              <rect x="4" y="17" width="16" height="2" />
            </svg>
          </button>

          <h1
            v-if="pageTitle"
            :id="pageTitleId"
            data-testid="app-bar-title"
            class="truncate text-lg lg:text-xl font-bold text-ink"
          >
            {{ pageTitle }}
          </h1>
        </div>

        <!-- Right: jobs indicator + search + theme toggle + user menu -->
        <div class="flex shrink-0 items-center space-x-3">
          <!-- Background-jobs indicator: only present while work is in flight -->
          <div
            v-if="jobsStore.activeCount > 0"
            id="header-jobs-indicator"
            class="relative inline-flex"
          >
            <!--
              The jobs button sits mid-cluster (search/theme/user-menu are to
              its right), so a button-anchored `right-0` dropdown runs off the
              LEFT edge on a phone. Below `sm` we pin the panel to the viewport's
              right edge with a width cap so it always stays on screen; at `sm`+
              the button has room, so restore the under-button anchor. AppPopover
              provides Escape/focus-return/outside-close + the z-token.
            -->
            <AppPopover
              :open="jobsMenuOpen"
              align="none"
              :panel-attrs="{ id: 'header-jobs-dropdown' }"
              panel-class="origin-top-right fixed top-16 right-2 w-72 max-w-[calc(100vw-1rem)] sm:absolute sm:top-full sm:right-0 sm:mt-1 sm:w-auto sm:min-w-64 sm:max-w-none py-1.5 overflow-hidden"
              @update:open="jobsMenuOpen = $event"
            >
              <template #trigger="{ open, toggle, triggerRef }">
                <button
                  :ref="triggerRef"
                  id="header-jobs-button"
                  data-testid="header-jobs-button"
                  class="relative w-8 h-8 flex items-center justify-center bg-panel hover:bg-tile rounded-full"
                  aria-haspopup="true"
                  :aria-expanded="open"
                  :aria-label="`${jobsStore.activeCount} background job(s) running`"
                  @click.stop="toggle"
                >
                  <span class="sr-only">Background jobs running</span>
                  <svg
                    class="w-5 h-5 animate-spin text-brand"
                    viewBox="0 0 24 24"
                    fill="none"
                    xmlns="http://www.w3.org/2000/svg"
                    aria-hidden="true"
                  >
                    <circle
                      class="opacity-25"
                      cx="12"
                      cy="12"
                      r="9"
                      stroke="currentColor"
                      stroke-width="3"
                    />
                    <path
                      class="opacity-90"
                      fill="currentColor"
                      d="M12 3a9 9 0 0 1 9 9h-3a6 6 0 0 0-6-6V3Z"
                    />
                  </svg>
                  <span
                    data-testid="header-jobs-count"
                    aria-live="polite"
                    class="absolute -top-1 -right-1 min-w-4 h-4 px-1 flex items-center justify-center text-xs font-semibold text-on-brand bg-brand-fill rounded-full"
                    >{{ jobsStore.activeCount }}</span
                  >
                </button>
              </template>

              <div
                class="pt-0.5 pb-2 px-3 mb-1 border-b border-line text-xs font-semibold uppercase text-ink-secondary"
              >
                Processing
              </div>
              <ul class="max-h-64 overflow-y-auto">
                <li v-for="doc in jobsStore.activeList" :key="doc.id" data-testid="header-jobs-item">
                  <RouterLink
                    class="flex items-center justify-between gap-3 text-sm py-1 px-3 hover:bg-tile"
                    :to="`/documents/${doc.id}`"
                    @click="jobsMenuOpen = false"
                  >
                    <span class="truncate text-ink">{{
                      doc.title || `Document #${doc.id}`
                    }}</span>
                    <span class="shrink-0 text-xs text-ink-secondary">{{
                      stageLabel(doc.status)
                    }}</span>
                  </RouterLink>
                </li>
              </ul>
              <div class="border-t border-line mt-1 pt-1">
                <RouterLink
                  data-testid="header-jobs-viewall"
                  class="font-medium text-sm text-brand hover:text-brand flex items-center py-1 px-3"
                  to="/jobs"
                  @click="jobsMenuOpen = false"
                >
                  View all jobs
                </RouterLink>
              </div>
            </AppPopover>
          </div>

          <!-- Search trigger -->
          <button
            id="header-search-button"
            class="w-8 h-8 flex items-center justify-center bg-panel hover:bg-tile rounded-full"
            data-testid="header-search-button"
            @click="$emit('open-search')"
          >
            <span class="sr-only">Search</span>
            <svg
              class="fill-current text-ink-secondary/80"
              width="16"
              height="16"
              viewBox="0 0 16 16"
              xmlns="http://www.w3.org/2000/svg"
            >
              <path
                d="M7 14c-3.86 0-7-3.14-7-7s3.14-7 7-7 7 3.14 7 7-3.14 7-7 7ZM7 2C4.243 2 2 4.243 2 7s2.243 5 5 5 5-2.243 5-5-2.243-5-5-5Z"
              />
              <path
                d="M15.707 14.293 13.314 11.9a8.019 8.019 0 0 1-1.414 1.414l2.393 2.393a.997.997 0 0 0 1.414 0 .999.999 0 0 0 0-1.414Z"
              />
            </svg>
          </button>

          <ThemeToggle />

          <!-- User menu -->
          <div id="header-user-menu" class="relative inline-flex">
            <AppPopover
              :open="userMenuOpen"
              align="right"
              :panel-attrs="{ id: 'header-user-menu-dropdown' }"
              panel-class="origin-top-right absolute top-full w-66 max-w-[calc(100vw-2rem)] mt-1 py-1.5 overflow-hidden"
              @update:open="userMenuOpen = $event"
            >
              <template #trigger="{ open, toggle, triggerRef }">
                <button
                  :ref="triggerRef"
                  id="header-user-menu-button"
                  class="inline-flex items-center justify-center group"
                  aria-haspopup="true"
                  :aria-expanded="open"
                  @click.stop="toggle"
                >
                  <!-- The cluster this sits in never shrinks, so the name is
                       capped and truncates: a long name must not squeeze the
                       page's <h1> beside the hamburger to nothing on a phone. -->
                  <div class="flex items-center truncate">
                    <span
                      class="truncate max-w-20 sm:max-w-48 ml-2 text-sm font-medium text-ink-secondary group-hover:text-ink"
                      >{{ displayName }}</span
                    >
                    <svg
                      class="w-3 h-3 shrink-0 ml-1 fill-current text-ink-secondary"
                      viewBox="0 0 12 12"
                    >
                      <path d="M5.9 11.4L.5 6l1.4-1.4 4 4 4-4L11.3 6z" />
                    </svg>
                  </div>
                </button>
              </template>

              <div
                class="pt-0.5 pb-2 px-3 mb-1 border-b border-line"
              >
                <div class="font-medium text-ink">
                  {{ displayName }}
                </div>
                <div class="text-xs text-ink-secondary italic">
                  {{ authStore.user?.username }}
                </div>
              </div>
              <div data-testid="header-households">
                <div class="px-3 pt-1.5 pb-1 text-[13px] font-semibold text-ink-secondary">
                  Household
                </div>
                <p
                  v-if="householdsFailed"
                  class="px-3 py-1 text-sm text-ink-secondary"
                  data-testid="household-load-error"
                >
                  Your households could not be loaded.
                </p>
                <HouseholdList
                  v-else
                  :households="households"
                  :can-create="!authStore.isDemo"
                  :busy="switching"
                  @choose="switchTo"
                  @create="openCreate"
                />
                <p
                  v-if="switchError"
                  role="alert"
                  class="px-3 pt-1 text-sm text-error-ink"
                  data-testid="household-switch-error"
                >
                  {{ switchError }}
                </p>
              </div>
              <ul class="mt-1.5 border-t border-line pt-1">
                <li>
                  <RouterLink
                    class="font-medium text-sm text-brand hover:text-brand flex items-center py-1 px-3"
                    to="/settings"
                    @click="userMenuOpen = false"
                  >
                    Settings
                  </RouterLink>
                </li>
                <li>
                  <button
                    class="font-medium text-sm text-brand hover:text-brand flex items-center py-1 px-3 w-full text-left"
                    data-testid="header-sign-out"
                    @click="handleSignOut"
                  >
                    Sign out
                  </button>
                </li>
              </ul>
            </AppPopover>
          </div>
        </div>
      </div>
    </div>
    <CreateHouseholdDialog :open="createOpen" @close="createOpen = false" />
  </header>
</template>
