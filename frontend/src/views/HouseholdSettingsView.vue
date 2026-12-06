<script setup lang="ts">
/**
 * The household page (`/household`; mockup 261203-household-settings,
 * decided 1A): what the members of the household this session works in share.
 *
 * Tabs, each shown only to the roles that may use it (docs/api.md §1.26):
 *   - Members: member and above (read-only below admin), with Leave.
 *   - Invites: admin and above.
 *   - Email-in: member and above (the address read-only below admin).
 *   - AI usage: member and above.
 *   - Storage: member and above, read-only (the operator sets the limits).
 *   - Email triage: member and above (read-only; moved from Settings).
 *   - PDF passwords: admin and above (how many, and replace or clear them).
 *   - Taxonomy: admin and above (Admin's former Metadata tab, as it was).
 *   - Export and delete: owner.
 * A viewer may not list the members, so a viewer sees the household's name
 * and Leave only. (The Email triage API would answer a viewer too, but the
 * view is about how mail is filed, which a viewer cannot act on; the
 * decided mockup gives a viewer the name and Leave. Email-in's read is open
 * to a viewer too, and is kept from them for the same reason.)
 *
 * Every allowed tab is mounted, shown with `v-show`, and told when it shows
 * (`active`), so each loads its data the first time it is opened. `?tab=<id>`
 * opens a tab (the Ask page's budget banner links to AI usage). Tab selection
 * is otherwise local state, like Settings and Admin.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { AppBanner, AppButton, PageHeader } from '@/components/app'
import { getHousehold, roleLabel, type Household } from '@/api/households'
import { atLeast, useAuthStore, type HouseholdRole } from '@/stores/auth'
import MembersPanel from '@/components/household/MembersPanel.vue'
import InvitesPanel from '@/components/household/InvitesPanel.vue'
import EmailInPanel from '@/components/household/EmailInPanel.vue'
import AiUsagePanel from '@/components/household/AiUsagePanel.vue'
import StoragePanel from '@/components/household/StoragePanel.vue'
import PdfPasswordsPanel from '@/components/household/PdfPasswordsPanel.vue'
import EmailTriagePanel from '@/components/household/EmailTriagePanel.vue'
import ExportPanel from '@/components/household/ExportPanel.vue'
import LeaveHouseholdCard from '@/components/household/LeaveHouseholdCard.vue'
import RenameHouseholdDialog from '@/components/household/RenameHouseholdDialog.vue'
import AdminMetadataPanel from './admin/AdminMetadataPanel.vue'

type Tab =
  | 'members'
  | 'invites'
  | 'email-in'
  | 'ai-usage'
  | 'storage'
  | 'email-triage'
  | 'pdf-passwords'
  | 'taxonomy'
  | 'export'

/** Each tab and the least role that sees it. */
const ALL_TABS: { id: Tab; label: string; least: HouseholdRole }[] = [
  { id: 'members', label: 'Members', least: 'member' },
  { id: 'invites', label: 'Invites', least: 'admin' },
  { id: 'email-in', label: 'Email-in', least: 'member' },
  { id: 'ai-usage', label: 'AI usage', least: 'member' },
  { id: 'storage', label: 'Storage', least: 'member' },
  { id: 'email-triage', label: 'Email triage', least: 'member' },
  { id: 'pdf-passwords', label: 'PDF passwords', least: 'admin' },
  { id: 'taxonomy', label: 'Taxonomy', least: 'admin' },
  { id: 'export', label: 'Export and delete', least: 'owner' },
]

const auth = useAuthStore()
const route = useRoute()

const household = ref<Household | null>(null)
const loading = ref(true)
const loadFailed = ref(false)
const renameOpen = ref(false)
const tab = ref<Tab>('members')

const role = computed<HouseholdRole>(() => household.value?.role ?? 'viewer')
const tabs = computed(() => ALL_TABS.filter((t) => atLeast(role.value, t.least)))
const shown = computed(() => new Set(tabs.value.map((t) => t.id)))
const canRename = computed(() => atLeast(role.value, 'admin'))

function pickTab(): void {
  const asked = route.query.tab
  const fromLink = tabs.value.find((t) => t.id === asked)
  tab.value = fromLink?.id ?? tabs.value[0]?.id ?? 'members'
}

async function load(): Promise<void> {
  loading.value = true
  loadFailed.value = false
  try {
    household.value = await getHousehold()
    pickTab()
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

function onRenamed(renamed: Household): void {
  household.value = renamed
  // The user menu and the switcher read the name from the auth store.
  const active = auth.user?.active_household
  if (active && active.id === renamed.id) active.name = renamed.name
  renameOpen.value = false
}

const article = (r: HouseholdRole) => (r === 'admin' || r === 'owner' ? 'an' : 'a')
const yourRole = computed(() =>
  role.value === 'owner' ? 'You are its owner.' : `You are ${article(role.value)} ${roleLabel(role.value).toLowerCase()} here.`,
)

onMounted(load)
// A link to another tab while the page is open (the budget banner's, say).
watch(
  () => route.query.tab,
  () => {
    if (household.value) pickTab()
  },
)

// Nine tabs are wider than a phone: the list scrolls sideways (SettingsView).
const tabClass = (active: boolean): string =>
  [
    'shrink-0 whitespace-nowrap px-4 py-2 text-sm font-medium border-b-2 transition cursor-pointer',
    active ? 'border-brand text-brand' : 'border-transparent text-ink-secondary hover:text-ink',
  ].join(' ')
</script>

<template>
  <div id="household-page" class="w-full">
    <PageHeader title="Household" />

    <p v-if="loading" class="text-ink-secondary" data-testid="household-loading">Loading the household…</p>

    <div v-else-if="loadFailed" class="space-y-3" data-testid="household-load-error">
      <AppBanner variant="error">
        <p>The household didn't load. Try again.</p>
      </AppBanner>
      <AppButton variant="secondary" data-testid="household-retry" @click="load">Try again</AppButton>
    </div>

    <template v-else-if="household">
      <div class="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div class="min-w-0">
          <h2 class="truncate text-base font-[650] text-ink" data-testid="household-name">{{ household.name }}</h2>
          <p class="text-[13px] text-ink-secondary" data-testid="household-your-role">{{ yourRole }}</p>
        </div>
        <AppButton v-if="canRename" variant="secondary" data-testid="household-rename" @click="renameOpen = true">
          Rename
        </AppButton>
      </div>

      <div v-if="tabs.length" role="tablist" aria-label="Household" class="mb-6 flex gap-1 overflow-x-auto border-b border-line">
        <button
          v-for="t in tabs"
          :id="`household-tab-${t.id}`"
          :key="t.id"
          role="tab"
          type="button"
          :aria-selected="tab === t.id"
          :aria-controls="`household-panel-${t.id}`"
          :tabindex="tab === t.id ? 0 : -1"
          :class="tabClass(tab === t.id)"
          :data-testid="`household-tab-${t.id}-btn`"
          @click="tab = t.id"
        >
          {{ t.label }}
        </button>
      </div>

      <section
        v-if="shown.has('members')"
        v-show="tab === 'members'"
        id="household-panel-members"
        role="tabpanel"
        aria-labelledby="household-tab-members"
        data-testid="household-tab-members"
      >
        <MembersPanel :household="household" :active="tab === 'members'" />
      </section>
      <section
        v-if="shown.has('invites')"
        v-show="tab === 'invites'"
        id="household-panel-invites"
        role="tabpanel"
        aria-labelledby="household-tab-invites"
        data-testid="household-tab-invites"
      >
        <InvitesPanel :household="household" :active="tab === 'invites'" />
      </section>
      <section
        v-if="shown.has('email-in')"
        v-show="tab === 'email-in'"
        id="household-panel-email-in"
        role="tabpanel"
        aria-labelledby="household-tab-email-in"
        data-testid="household-tab-email-in"
      >
        <EmailInPanel :household="household" :active="tab === 'email-in'" />
      </section>
      <section
        v-if="shown.has('ai-usage')"
        v-show="tab === 'ai-usage'"
        id="household-panel-ai-usage"
        role="tabpanel"
        aria-labelledby="household-tab-ai-usage"
        data-testid="household-tab-ai-usage"
      >
        <AiUsagePanel :household="household" :active="tab === 'ai-usage'" />
      </section>
      <section
        v-if="shown.has('storage')"
        v-show="tab === 'storage'"
        id="household-panel-storage"
        role="tabpanel"
        aria-labelledby="household-tab-storage"
        data-testid="household-tab-storage"
      >
        <StoragePanel :household="household" :active="tab === 'storage'" />
      </section>
      <section
        v-if="shown.has('email-triage')"
        v-show="tab === 'email-triage'"
        id="household-panel-email-triage"
        role="tabpanel"
        aria-labelledby="household-tab-email-triage"
        data-testid="household-tab-email-triage"
      >
        <EmailTriagePanel :active="tab === 'email-triage'" />
      </section>
      <section
        v-if="shown.has('pdf-passwords')"
        v-show="tab === 'pdf-passwords'"
        id="household-panel-pdf-passwords"
        role="tabpanel"
        aria-labelledby="household-tab-pdf-passwords"
        data-testid="household-tab-pdf-passwords"
      >
        <PdfPasswordsPanel :household="household" :active="tab === 'pdf-passwords'" />
      </section>
      <section
        v-if="shown.has('taxonomy')"
        v-show="tab === 'taxonomy'"
        id="household-panel-taxonomy"
        role="tabpanel"
        aria-labelledby="household-tab-taxonomy"
        data-testid="household-tab-taxonomy"
      >
        <AdminMetadataPanel :active="tab === 'taxonomy'" />
      </section>
      <section
        v-if="shown.has('export')"
        v-show="tab === 'export'"
        id="household-panel-export"
        role="tabpanel"
        aria-labelledby="household-tab-export"
        data-testid="household-tab-export"
      >
        <ExportPanel :household="household" :active="tab === 'export'" />
      </section>

      <!-- A viewer may not list the members: the household and Leave only.
           A demo account cannot leave: its only household is the demo's. -->
      <LeaveHouseholdCard v-if="!tabs.length && !auth.isDemo" :household="household" />

      <RenameHouseholdDialog
        v-if="canRename"
        :open="renameOpen"
        :current-name="household.name"
        @close="renameOpen = false"
        @renamed="onRenamed"
      />
    </template>
  </div>
</template>
