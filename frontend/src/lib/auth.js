import { reactive } from 'vue'
import { api, setAuthToken, getAuthToken } from './api.js'

export const auth = reactive({
  user: null,
  knowledgeBases: [],
  ready: false,
  loading: false
})

let loaded = false

export async function ensureAuthLoaded(force = false) {
  if (loaded && !force) return auth.user
  loaded = true
  auth.loading = true
  try {
    if (!getAuthToken()) {
      // Cookie may still be valid (HttpOnly); try /me.
    }
    // 使用公开的 /api/auth/session 探测登录态：未登录返回 200，控制台不再常驻 401（P2）
    const data = await api.authSession()
    auth.user = data.authenticated ? data.user : null
    auth.knowledgeBases = data.knowledgeBases || []
    if (!data.authenticated) setAuthToken('')
  } catch {
    auth.user = null
    auth.knowledgeBases = []
    setAuthToken('')
  } finally {
    auth.loading = false
    auth.ready = true
  }
  return auth.user
}

export async function login(username, password) {
  const data = await api.login(username, password)
  setAuthToken(data.token)
  auth.user = data.user
  auth.knowledgeBases = data.knowledgeBases || []
  auth.ready = true
  loaded = true
  return data.user
}

export async function logout() {
  try { await api.logout() } catch {}
  setAuthToken('')
  auth.user = null
  auth.knowledgeBases = []
}

export async function refreshAuth() {
  return ensureAuthLoaded(true)
}

export function isAdmin() {
  return auth.user?.role === 'admin'
}
