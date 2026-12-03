<script setup lang="ts">
/**
 * Admin console (route `/admin`; the router guard lets in the operator and an
 * admin or owner of the household being worked in).
 *
 * Tabs (in display order), each backed by an /api/admin/* endpoint:
 *   - Users: list every user, toggle admin/active, create and delete users.
 *   - Metadata: senders / recipients / kinds management.
 *   - Architecture: the project's architecture docs, markdown → sanitised HTML
 *     (same marked + DOMPurify pipeline as the note authoring/reader views).
 *   - Coverage: the latest CI-generated coverage figures per test type.
 *   - System: version/build, deployment topology, runtime config, DB stats.
 * Each user sees only the tabs they may use (docs/admin.md §1.3): Metadata for
 * a household admin, the other four for the operator. A tab not shown is not
 * mounted either, so its panel never asks for what the server would refuse.
 * Tab selection is local state (no sub-routes).
 */
import { computed, ref } from 'vue'
import { PageHeader } from '@/components/app'
import { useAuthStore } from '@/stores/auth'
import AdminArchitecturePanel from './admin/AdminArchitecturePanel.vue'
import AdminCoveragePanel from './admin/AdminCoveragePanel.vue'
import AdminMetadataPanel from './admin/AdminMetadataPanel.vue'
import AdminSystemPanel from './admin/AdminSystemPanel.vue'
import AdminUsersPanel from './admin/AdminUsersPanel.vue'

type Tab = 'users' | 'metadata' | 'architecture' | 'coverage' | 'system'

const ALL_TABS: { id: Tab; label: string; operator: boolean }[] = [
  { id: 'users', label: 'Users', operator: true },
  { id: 'metadata', label: 'Metadata', operator: false },
  { id: 'architecture', label: 'Architecture', operator: true },
  { id: 'coverage', label: 'Coverage', operator: true },
  { id: 'system', label: 'System', operator: true },
]

const auth = useAuthStore()
const TABS = computed(() =>
  ALL_TABS.filter((t) => (t.operator ? auth.isOperator : auth.isHouseholdAdmin)),
)
const shown = computed(() => new Set(TABS.value.map((t) => t.id)))
const tab = ref<Tab>(TABS.value[0]?.id ?? 'metadata')

const tabClass = (active: boolean): string =>
  [
    'px-4 py-2 -mb-px text-sm font-medium border-b-2 transition cursor-pointer',
    active
      ? 'border-brand text-brand'
      : 'border-transparent text-ink-secondary hover:text-ink',
  ].join(' ')
</script>

<template>
  <div id="admin-page">
    <PageHeader title="Admin" />

    <div
      role="tablist"
      class="flex gap-1 border-b border-line mb-6"
    >
      <button
        v-for="t in TABS"
        :key="t.id"
        role="tab"
        type="button"
        :aria-selected="tab === t.id"
        :tabindex="tab === t.id ? 0 : -1"
        :class="tabClass(tab === t.id)"
        :data-testid="`admin-tab-${t.id}-btn`"
        @click="tab = t.id"
      >
        {{ t.label }}
      </button>
    </div>

    <!-- System tab -->
    <section v-if="shown.has('system')" v-show="tab === 'system'" role="tabpanel" data-testid="admin-tab-system">
      <AdminSystemPanel />
    </section>

    <!-- Architecture tab -->
    <section v-if="shown.has('architecture')" v-show="tab === 'architecture'" role="tabpanel" data-testid="admin-tab-architecture">
      <AdminArchitecturePanel />
    </section>

    <!-- Coverage tab -->
    <section v-if="shown.has('coverage')" v-show="tab === 'coverage'" role="tabpanel" data-testid="admin-tab-coverage">
      <AdminCoveragePanel />
    </section>

    <!-- Users tab -->
    <section v-if="shown.has('users')" v-show="tab === 'users'" role="tabpanel" data-testid="admin-tab-users">
      <AdminUsersPanel />
    </section>

    <!-- Metadata tab (senders / recipients / kinds management) -->
    <section v-if="shown.has('metadata')" v-show="tab === 'metadata'" role="tabpanel" data-testid="admin-tab-metadata">
      <AdminMetadataPanel :active="tab === 'metadata'" />
    </section>
  </div>
</template>
