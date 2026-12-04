<script setup lang="ts">
/**
 * The sign-in card every account page uses (LoginView's look): the logo,
 * then the page. `wide` makes room for a document (the terms).
 */
import AppLogo from '@/components/layout/AppLogo.vue'

defineProps<{ wide?: boolean }>()
</script>

<template>
  <div class="min-h-[100dvh] flex items-center justify-center bg-canvas px-4 py-8">
    <main class="card w-full p-8" :class="wide ? 'max-w-3xl' : 'max-w-md'">
      <div class="account-logo mb-6">
        <AppLogo />
      </div>
      <slot />
    </main>
  </div>
</template>

<style scoped>
/* AppLogo hides its name at lg+ unless the desktop sidebar is expanded. These
   pages have no sidebar, so the name always shows. */
.account-logo :deep(.app-logo__name) {
  opacity: 1;
}
</style>
