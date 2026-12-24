<script setup>
import { onMounted } from 'vue'
import { RouterView } from 'vue-router'
import ToastHost from './components/ToastHost.vue'
import CommandPalette from './components/CommandPalette.vue'
import { loadBranding } from './lib/brand.js'

onMounted(() => { loadBranding() })
</script>

<template>
  <RouterView />
  <ToastHost />
  <CommandPalette />
</template>
