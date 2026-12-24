import { reactive } from 'vue'
import { api } from './lib/api.js'

export const store = reactive({
  stats: null,
  services: [],
  online: false,
  loading: true,
  refreshing: false,
  toasts: []
})

export function toast(message, tone = 'success', title = '') {
  const id = Math.random().toString(36).slice(2)
  store.toasts.push({ id, message, tone, title })
  setTimeout(() => dismissToast(id), 4200)
}

export function dismissToast(id) {
  const i = store.toasts.findIndex(t => t.id === id)
  if (i >= 0) store.toasts.splice(i, 1)
}

export async function refreshStats(silent = true) {
  store.refreshing = true
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const data = await api.stats()
      store.stats = data
      store.services = data.services || []
      store.online = true
      store.loading = false
      store.refreshing = false
      return data
    } catch (e) {
      store.online = false
      if (e.status === 401 || e.status === 403) {
        store.loading = false
        store.refreshing = false
        return null
      }
      if (attempt < 2) await new Promise(r => setTimeout(r, 1200))
      else {
        if (!silent) toast(e.message, 'error', '后端连接失败')
        store.loading = false
        store.refreshing = false
      }
    }
  }
  return null
}

export function formatNum(n) {
  return Number(n || 0).toLocaleString('zh-CN')
}
