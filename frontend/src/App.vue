<script setup>
import { onBeforeUnmount, onMounted } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import ToastHost from './components/ToastHost.vue'
import CommandPalette from './components/CommandPalette.vue'
import { loadBranding } from './lib/brand.js'
import { auth } from './lib/auth.js'
import { setAuthToken } from './lib/api.js'
import { toast } from './store.js'

const router = useRouter()
const route = useRoute()
let expiredLock = false

function onAuthExpired() {
  if (expiredLock || route.path === '/login') return
  expiredLock = true
  setAuthToken('')
  auth.user = null
  auth.knowledgeBases = []
  toast('登录态已过期，请重新登录', 'info', '会话已过期')
  router.replace({ path: '/login', query: { redirect: route.fullPath } })
  setTimeout(() => { expiredLock = false }, 2000)
}

onMounted(() => {
  loadBranding()
  window.addEventListener('auth-expired', onAuthExpired)
})

onBeforeUnmount(() => {
  window.removeEventListener('auth-expired', onAuthExpired)
})
</script>

<template>
  <RouterView />
  <ToastHost />
  <CommandPalette />
</template>
