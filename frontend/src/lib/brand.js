import { reactive } from 'vue'
import { api } from './api.js'
import { themeState } from './theme.js'

export const DEFAULT_BRAND = {
  mark: 'CK',
  name: 'charl 的知识工作台',
  adminName: 'charl 的知识工作台',
  adminSub: '企业知识治理与智能问答后台',
  portalName: 'charl 的知识助手',
  portalSub: '企业知识库 · 智能问答',
  primaryColor: '#6366f1',
  version: 'v3.0'
}

export const BRAND = reactive({ ...DEFAULT_BRAND })
let activeHex = DEFAULT_BRAND.primaryColor

function clamp(n) { return Math.max(0, Math.min(255, Math.round(n))) }
function hexToRgb(hex) {
  const m = String(hex || '').match(/^#?([0-9a-fA-F]{6})$/)
  if (!m) return null
  const n = parseInt(m[1], 16)
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 }
}
function rgbToHex({ r, g, b }) {
  return '#' + [r, g, b].map(v => clamp(v).toString(16).padStart(2, '0')).join('')
}
function mix(a, b, t) {
  return { r: a.r + (b.r - a.r) * t, g: a.g + (b.g - a.g) * t, b: a.b + (b.b - a.b) * t }
}

export function applyBrandTheme(hex = activeHex) {
  if (typeof document === 'undefined') return
  const base = hexToRgb(hex)
  if (!base) return
  activeHex = rgbToHex(base)
  const isDark = (document.documentElement.getAttribute('data-theme') || themeState.mode) !== 'light'
  const white = { r: 255, g: 255, b: 255 }
  const black = { r: 10, g: 12, b: 18 }
  const root = document.documentElement.style

  root.setProperty('--blue', activeHex)
  root.setProperty('--blue-rgb', `${base.r}, ${base.g}, ${base.b}`)
  root.setProperty('--blue-2', rgbToHex(mix(base, white, isDark ? 0.30 : 0.20)))
  root.setProperty('--blue-hover', rgbToHex(mix(base, isDark ? white : black, isDark ? 0.12 : 0.14)))

  if (isDark) {
    root.setProperty('--blue-soft', `rgba(${base.r}, ${base.g}, ${base.b}, .14)`)
    root.setProperty('--blue-border', `rgba(${base.r}, ${base.g}, ${base.b}, .34)`)
    root.setProperty('--blue-ink', rgbToHex(mix(base, white, 0.48)))
    root.setProperty('--ring', `0 0 0 3px rgba(${base.r}, ${base.g}, ${base.b}, .26)`)
    root.setProperty('--accent-glow', `0 0 28px -6px rgba(${base.r}, ${base.g}, ${base.b}, .52)`)
  } else {
    root.setProperty('--blue-soft', `rgba(${base.r}, ${base.g}, ${base.b}, .09)`)
    root.setProperty('--blue-border', `rgba(${base.r}, ${base.g}, ${base.b}, .26)`)
    root.setProperty('--blue-ink', rgbToHex(mix(base, black, 0.24)))
    root.setProperty('--ring', `0 0 0 3px rgba(${base.r}, ${base.g}, ${base.b}, .16)`)
    root.setProperty('--accent-glow', `0 8px 24px -8px rgba(${base.r}, ${base.g}, ${base.b}, .42)`)
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('theme-changed', () => applyBrandTheme(activeHex))
}

export function applyBranding(data = {}) {
  Object.assign(BRAND, DEFAULT_BRAND, data || {})
  activeHex = BRAND.primaryColor || DEFAULT_BRAND.primaryColor
  applyBrandTheme(activeHex)
  if (typeof document !== 'undefined') {
    document.title = `${BRAND.name} · ${BRAND.portalSub}`
  }
}

export async function loadBranding() {
  try {
    const res = await api.branding()
    if (res?.branding) applyBranding(res.branding)
    else applyBrandTheme(BRAND.primaryColor)
  } catch {
    applyBrandTheme(BRAND.primaryColor)
  }
}
