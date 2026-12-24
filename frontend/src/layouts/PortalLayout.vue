<script setup>
import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import { api } from '../lib/api.js'
import { auth, ensureAuthLoaded, logout } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'
import { toast } from '../store.js'

const router = useRouter()
const route = useRoute()

const portal = reactive({
  knowledgeBases: [],
  selectedKbId: localStorage.getItem('portal_kb') || '',
  debug: false,
  loading: false,
  user: null
})

const selectedKb = computed(() => portal.knowledgeBases.find(k => k.id === portal.selectedKbId) || null)
const runtime = ref(null)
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

onMounted(async () => {
  const user = await ensureAuthLoaded()
  portal.user = user
  if (!user) { router.replace('/login'); return }
  await Promise.all([loadKbs(), loadRuntime()])
  window.addEventListener('focus', onWindowFocus)
  healthTimer = setInterval(loadRuntime, 30000)
})

onBeforeUnmount(() => {
  if (healthTimer) clearInterval(healthTimer)
  window.removeEventListener('focus', onWindowFocus)
})

async function doLogout() {
  await logout()
  router.replace('/login')
}
</script>

<template>
  <div class="portal-shell">
    <header class="portal-topbar">
      <div class="portal-brand" @click="router.push('/chat')">
        <div class="brand-logo" style="width:36px;height:36px;border-radius:10px;font-size:13px">{{ BRAND.mark }}</div>
        <div>
          <div class="portal-brand-name">{{ BRAND.portalName }}</div>
          <div class="portal-brand-sub">{{ BRAND.portalSub }}</div>
        </div>
      </div>

      <div class="portal-kb-picker">
        <span class="portal-kb-label">知识库</span>
        <select v-model="portal.selectedKbId" class="mini-select portal-kb-select">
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
          <Icon :name="runtime.llmMode === 'llm' ? 'sparkles' : 'database'" :size="12" />
          {{ runtime.llmMode === 'llm' ? 'LLM 模式' : '本地检索' }}
        </span>
        <label v-if="auth.user?.role === 'admin'" class="portal-debug" title="管理员调试视图">
          <input v-model="portal.debug" type="checkbox" /> 调试视图
        </label>
        <div class="portal-user-info" v-if="auth.user">
          <div class="portal-user-name">{{ auth.user.display_name }}</div>
          <div class="portal-user-dept">{{ auth.user.department || auth.user.username }}</div>
        </div>
        <router-link v-if="auth.user?.role === 'admin'" to="/admin/dashboard" class="btn sm ghost portal-admin-link">
          管理后台 <Icon name="external" :size="13" />
        </router-link>
        <button class="icon-btn" title="退出登录" aria-label="退出登录" @click="doLogout"><Icon name="logout" :size="16" /></button>
      </div>
    </header>
    <main class="portal-main">
      <router-view />
    </main>
  </div>
</template>
