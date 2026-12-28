<script setup>
import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import PasswordModal from '../components/PasswordModal.vue'
import { api } from '../lib/api.js'
import { auth, ensureAuthLoaded, logout } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'
import { themeState, toggleThemeMode } from '../lib/theme.js'
import { toast } from '../store.js'

const router = useRouter()

const portal = reactive({
  knowledgeBases: [],
  selectedKbId: localStorage.getItem('portal_kb') || '',
  debug: false,
  loading: false,
  user: null
})

const selectedKb = computed(() => portal.knowledgeBases.find(k => k.id === portal.selectedKbId) || null)
const runtime = ref(null)
const menuOpen = ref(false)
const menuRef = ref(null)
const pwdOpen = ref(false)
let healthTimer = null

provide('portal', portal)

async function loadRuntime() {
  try {
    const data = await api.health()
    runtime.value = data.runtime || null
  } catch {}
}

const modeTitle = computed(() => {
  const r = runtime.value
  if (!r) return '正在获取服务状态'
  if (r.llmMode === 'llm') return `当前由大模型 ${r.llmModel || ''} 基于知识库证据生成回答`
  return '未配置或已关闭大模型，当前由本地检索片段抽取生成回答'
})

async function loadKbs() {
  portal.loading = true
  try {
    const data = await api.kbs()
    portal.knowledgeBases = data.knowledgeBases || []
    auth.knowledgeBases = portal.knowledgeBases
    if (portal.selectedKbId && !portal.knowledgeBases.some(k => k.id === portal.selectedKbId)) {
      portal.selectedKbId = ''
    }
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    portal.loading = false
  }
}

watch(() => portal.selectedKbId, v => {
  try { localStorage.setItem('portal_kb', v || '') } catch {}
})

function onWindowFocus() { loadRuntime() }
function onDocClick(e) {
  if (menuOpen.value && menuRef.value && !menuRef.value.contains(e.target)) {
    menuOpen.value = false
  }
}

onMounted(async () => {
  const user = await ensureAuthLoaded()
  portal.user = user
  if (!user) { router.replace('/login'); return }
  await Promise.all([loadKbs(), loadRuntime()])
  window.addEventListener('focus', onWindowFocus)
  document.addEventListener('click', onDocClick)
  healthTimer = setInterval(loadRuntime, 30000)
})

onBeforeUnmount(() => {
  if (healthTimer) clearInterval(healthTimer)
  window.removeEventListener('focus', onWindowFocus)
  document.removeEventListener('click', onDocClick)
})

async function doLogout() {
  menuOpen.value = false
  await logout()
  router.replace('/login')
}
</script>

<template>
  <div class="portal-shell">
    <header class="portal-topbar">
      <button type="button" class="portal-brand" @click="router.push('/chat')">
        <div class="brand-logo" style="width:32px;height:32px;border-radius:9px;font-size:12px">{{ BRAND.mark }}</div>
        <div>
          <div class="portal-brand-name">{{ BRAND.portalName }}</div>
          <div class="portal-brand-sub">{{ BRAND.portalSub }}</div>
        </div>
      </button>

      <div class="portal-kb-picker">
        <span class="portal-kb-label">知识库</span>
        <select v-model="portal.selectedKbId" class="mini-select portal-kb-select" aria-label="选择默认知识库">
          <option value="">全部已授权知识库</option>
          <option v-for="kb in portal.knowledgeBases" :key="kb.id" :value="kb.id">
            {{ kb.name }}（{{ kb.doc_count }} 篇）
          </option>
        </select>
        <span class="portal-kb-desc" v-if="selectedKb">{{ selectedKb.description || `${selectedKb.doc_count} 篇文档 · ${selectedKb.chunk_count} 个知识片段` }}</span>
        <span class="portal-kb-desc" v-else>共 {{ portal.knowledgeBases.length }} 个可访问知识库</span>
      </div>

      <div class="portal-user">
        <span v-if="runtime && auth.user?.role === 'admin'" class="badge portal-mode-chip" :class="runtime.llmMode === 'llm' ? 'green' : 'amber'" :title="modeTitle">
          <Icon :name="runtime.llmMode === 'llm' ? 'sparkles' : 'database'" :size="11" />
          {{ runtime.llmMode === 'llm' ? 'LLM 模式' : '本地检索' }}
        </span>
        <button class="icon-btn" :title="themeState.mode === 'dark' ? '切换浅色主题' : '切换暗夜主题'" :aria-label="themeState.mode === 'dark' ? '切换浅色主题' : '切换暗夜主题'" @click="toggleThemeMode">
          <Icon :name="themeState.mode === 'dark' ? 'sun' : 'moon'" :size="15" />
        </button>
        <router-link v-if="auth.user?.role === 'admin'" to="/admin/dashboard" class="btn sm soft portal-admin-link">
          管理后台 <Icon name="external" :size="12" />
        </router-link>

        <div ref="menuRef" class="portal-user-menu-wrap" v-if="auth.user">
          <button type="button" class="portal-avatar-btn" @click="menuOpen = !menuOpen">
            <span class="portal-avatar-dot">{{ (auth.user.display_name || auth.user.username).slice(0, 1) }}</span>
            <span class="portal-user-name">{{ auth.user.display_name }}</span>
            <Icon name="chevron-down" :size="12" style="color:var(--muted)" />
          </button>
          <div v-if="menuOpen" class="user-dropdown">
            <div class="ud-head">
              <div class="ud-name">{{ auth.user.display_name }}</div>
              <div class="ud-sub">{{ auth.user.department || auth.user.username }} · {{ auth.user.role === 'admin' ? '管理员' : '成员' }}</div>
            </div>
            <label v-if="auth.user.role === 'admin'" class="ud-item" style="cursor:pointer">
              <input v-model="portal.debug" type="checkbox" style="accent-color:var(--blue)" />
              <span>管理员调试视图</span>
            </label>
            <button type="button" class="ud-item" @click="menuOpen = false; pwdOpen = true">
              <Icon name="lock" :size="14" />修改密码
            </button>
            <button type="button" class="ud-item" @click="toggleThemeMode">
              <Icon :name="themeState.mode === 'dark' ? 'sun' : 'moon'" :size="14" />
              {{ themeState.mode === 'dark' ? '切换为浅色模式' : '切换为暗夜模式' }}
            </button>
            <div class="ud-sep" />
            <button type="button" class="ud-item danger" @click="doLogout">
              <Icon name="logout" :size="14" />退出登录
            </button>
          </div>
        </div>
      </div>
    </header>
    <main class="portal-main">
      <router-view />
    </main>
    <PasswordModal v-if="pwdOpen" @close="pwdOpen = false" />
  </div>
</template>
