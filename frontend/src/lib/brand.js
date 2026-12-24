import { reactive } from 'vue'
import { api } from './api.js'

export const DEFAULT_BRAND = {
  mark: 'CK',
  name: 'charl 的知识工作台',
  adminName: 'charl 的知识工作台',
  adminSub: '企业知识治理与智能问答后台',
  portalName: 'charl 的知识助手',
  portalSub: '企业知识库 · 智能问答',
  primaryColor: '#4f5ae8',
  version: 'v3.0'
}

export const BRAND = reactive({ ...DEFAULT_BRAND })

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

export function applyBrandTheme(hex) {
  if (typeof document === 'undefined') return
  const base = hexToRgb(hex)
  if (!base) return
  const white = { r: 255, g: 255, b: 255 }
  const black = { r: 16, g: 24, b: 40 }
  const root = document.documentElement.style
  root.setProperty('--blue', rgbToHex(base))
  root.setProperty('--blue-2', rgbToHex(mix(base, white, 0.22)))
  root.setProperty('--blue-hover', rgbToHex(mix(base, black, 0.14)))
  root.setProperty('--blue-soft', rgbToHex(mix(base, white, 0.91)))
  root.setProperty('--blue-border', rgbToHex(mix(base, white, 0.72)))
  root.setProperty('--blue-ink', rgbToHex(mix(base, black, 0.26)))
  root.setProperty('--ring', `0 0 0 4px rgba(${base.r}, ${base.g}, ${base.b}, .13)`)
}

export function applyBranding(data = {}) {
  Object.assign(BRAND, DEFAULT_BRAND, data || {})
  applyBrandTheme(BRAND.primaryColor)
  if (typeof document !== 'undefined') {
    document.title = `${BRAND.name} · ${BRAND.portalSub}`
  }
}

export async function loadBranding() {
  try {
    const res = await api.branding()
    if (res?.branding) applyBranding(res.branding)
  } catch {
    applyBrandTheme(BRAND.primaryColor)
  }
}
