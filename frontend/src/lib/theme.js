import { reactive } from 'vue'

const STORAGE_KEY = 'rag_workbench_theme'

function readInitialTheme() {
  if (typeof window === 'undefined') return 'dark'
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'dark' || saved === 'light') return saved
  } catch {}
  return 'dark'
}

export const themeState = reactive({
  mode: readInitialTheme()
})

export function applyThemeMode(mode = themeState.mode) {
  const next = mode === 'light' ? 'light' : 'dark'
  themeState.mode = next
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', next)
    document.documentElement.style.colorScheme = next
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', next === 'dark' ? '#08090c' : '#f7f8fa')
  }
  try { localStorage.setItem(STORAGE_KEY, next) } catch {}
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('theme-changed', { detail: next }))
  }
  return next
}

export function toggleThemeMode() {
  return applyThemeMode(themeState.mode === 'dark' ? 'light' : 'dark')
}

export function initTheme() {
  applyThemeMode(themeState.mode)
}
