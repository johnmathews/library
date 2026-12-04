<script setup lang="ts">
/**
 * Admin console (route `/admin`): the operator's alone (W35). It runs the
 * server, not a household, so an operator in no household still reaches it;
 * what a household's admins manage lives on the household page.
 *
 * Tabs (in display order):
 *   - Users: list every user, toggle admin/active, create and delete users.
 *   - AI spend: each household's AI spend this month and its cap.
 *   - Storage: each household's space and documents against its limits.
 *   - LLM backend: which backend Ask and extraction use (moved from Settings).
 *   - Architecture: the project's architecture docs, markdown → sanitised HTML
 *     (same marked + DOMPurify pipeline as the note authoring/reader views).
 *   - Coverage: the latest CI-generated coverage figures per test type.
 *   - System: version/build, deployment topology, runtime config, DB stats.
 * The panels that load over the network are told when they show (`active`)
 * and load the first time. Tab selection is local state (no sub-routes).
 */
import { ref } from 'vue'
import { PageHeader } from '@/components/app'
import AdminAiSpendPanel from './admin/AdminAiSpendPanel.vue'
import AdminStoragePanel from './admin/AdminStoragePanel.vue'
import AdminArchitecturePanel from './admin/AdminArchitecturePanel.vue'
import AdminCoveragePanel from './admin/AdminCoveragePanel.vue'
import AdminLlmBackendPanel from './admin/AdminLlmBackendPanel.vue'
import AdminSystemPanel from './admin/AdminSystemPanel.vue'
import AdminUsersPanel from './admin/AdminUsersPanel.vue'

type Tab = 'users' | 'ai-spend' | 'storage' | 'llm-backend' | 'architecture' | 'coverage' | 'system'

const TABS: { id: Tab; label: string }[] = [
  { id: 'users', label: 'Users' },
  { id: 'ai-spend', label: 'AI spend' },
  { id: 'storage', label: 'Storage' },
  { id: 'llm-backend', label: 'LLM backend' },
  { id: 'architecture', label: 'Architecture' },
  { id: 'coverage', label: 'Coverage' },
  { id: 'system', label: 'System' },
]

const tab = ref<Tab>('users')

// Seven tabs are wider than a phone: the list scrolls sideways (SettingsView).
const tabClass = (active: boolean): string =>
  [
    'shrink-0 whitespace-nowrap px-4 py-2 -mb-px text-sm font-medium border-b-2 transition cursor-pointer',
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
      aria-label="Admin"
      class="flex gap-1 overflow-x-auto border-b border-line mb-6"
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

    <section v-show="tab === 'users'" role="tabpanel" data-testid="admin-tab-users">
      <AdminUsersPanel />
    </section>

    <section v-show="tab === 'ai-spend'" role="tabpanel" data-testid="admin-tab-ai-spend">
      <AdminAiSpendPanel :active="tab === 'ai-spend'" />
    </section>

    <section v-show="tab === 'storage'" role="tabpanel" data-testid="admin-tab-storage">
      <AdminStoragePanel :active="tab === 'storage'" />
    </section>

    <section v-show="tab === 'llm-backend'" role="tabpanel" data-testid="admin-tab-llm-backend">
      <AdminLlmBackendPanel :active="tab === 'llm-backend'" />
    </section>

    <section v-show="tab === 'architecture'" role="tabpanel" data-testid="admin-tab-architecture">
      <AdminArchitecturePanel />
    </section>

    <section v-show="tab === 'coverage'" role="tabpanel" data-testid="admin-tab-coverage">
      <AdminCoveragePanel />
    </section>

    <section v-show="tab === 'system'" role="tabpanel" data-testid="admin-tab-system">
      <AdminSystemPanel />
    </section>
  </div>
</template>
