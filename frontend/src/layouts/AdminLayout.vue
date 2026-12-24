<script setup>
import { onMounted } from 'vue'
import AppSidebar from '../components/AppSidebar.vue'
import { ensureAuthLoaded } from '../lib/auth.js'
import { refreshStats } from '../store.js'

onMounted(async () => {
  await ensureAuthLoaded()
  refreshStats(true)
})
</script>

<template>
  <div class="app-shell">
    <AppSidebar />
    <main class="main">
      <router-view />
    </main>
  </div>
</template>
