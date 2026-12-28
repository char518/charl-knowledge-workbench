<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from './Icon.vue'
import PasswordModal from './PasswordModal.vue'
import { store, formatNum } from '../store.js'
import { auth, logout } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'
import { themeState, toggleThemeMode } from '../lib/theme.js'

const route = useRoute()
const statusOpen = ref(false)
const pwdOpen = ref(false)
const router = useRouter()

const groups = [
  {
    label: '工作台',
    items: [
      { path: '/admin/dashboard', id: 'dashboard', label: '总览看板', icon: 'home' }
    ]
  },
  {
    label: '知识资产',
    items: [
      { path: '/admin/kbs', id: 'kbs', label: '知识库管理', icon: 'folder' },
      { path: '/admin/sources', id: 'sources', label: '数据源管理', icon: 'link' },
      { path: '/admin/upload', id: 'upload', label: '上传入库', icon: 'upload' },
      { path: '/admin/documents', id: 'documents', label: '文档管理', icon: 'files', badge: () => store.stats?.documents?.n },
      { path: '/admin/chunks', id: 'chunks', label: 'Chunk 管理', icon: 'layers', badge: () => store.stats?.documents?.chunks }
    ]
  },
  {
    label: '检索与评测',
    items: [
      { path: '/admin/retrieval', id: 'retrieval', label: '检索调试', icon: 'search' },
      { path: '/admin/recall-tests', id: 'recall-tests', label: '召回测试', icon: 'target' }
    ]
  },
  {
    label: '运营与集成',
    items: [
      { path: '/admin/logs', id: 'logs', label: '日志与用量', icon: 'activity' },
      { path: '/admin/users', id: 'users', label: '成员管理', icon: 'shield' },
      { path: '/admin/model-config', id: 'model-config', label: '模型配置', icon: 'cpu' },
      { path: '/admin/api-keys', id: 'api-keys', label: '开放 API', icon: 'key' },
      { path: '/admin/im-bots', id: 'im-bots', label: '钉钉 / 飞书', icon: 'chat' },
      { path: '/admin/branding', id: 'branding', label: '品牌与外观', icon: 'sparkles' }
    ]
  }
]

const services = computed(() => store.services.length ? store.services : [
  { id: 'sqlite', name: '文档库', ok: store.online }, { id: 'milvus', name: 'Milvus', ok: store.online },
  { id: 'bm25', name: 'BM25', ok: store.online }, { id: 'ocr', name: 'OCR', ok: store.online }
])

function isActive(item) {
  return route.path === item.path || route.path.startsWith(item.path + '/')
}

function openCmdk() { window.dispatchEvent(new CustomEvent('cmdk-open')) }
async function doLogout() {
  await logout()
  router.replace('/login')
}
</script>

<template>
  <aside class="sidebar">
    <div class="sidebar-head">
      <div class="brand-logo">{{ BRAND.mark }}</div>
      <div class="brand-text" style="min-width:0">
        <div class="brand-name">{{ BRAND.adminName }}</div>
        <div class="brand-sub">{{ BRAND.adminSub }}</div>
      </div>
    </div>

    <button type="button" class="sidebar-cmdk" title="快速导航（⌘K / Ctrl+K）" @click="openCmdk">
      <span style="display:inline-flex;align-items:center;gap:7px"><Icon name="search" :size="13" />快速导航…</span>
      <kbd>⌘K</kbd>
    </button>

    <nav class="sidebar-nav">
      <template v-for="g in groups" :key="g.label">
        <div class="nav-group">{{ g.label }}</div>
        <button v-for="item in g.items" :key="item.id" type="button" class="nav-item" :class="{ active: isActive(item) }"
                :title="item.label" :aria-label="item.label" @click="router.push(item.path)">
          <span class="nav-icon"><Icon :name="item.icon" :size="15" /></span>
          <span>{{ item.label }}</span>
          <span v-if="item.badge && item.badge()" class="nav-badge">{{ formatNum(item.badge()) }}</span>
        </button>
      </template>
    </nav>

    <div class="sidebar-bottom">
      <button type="button" class="portal-launch-btn" title="前往员工问答门户" aria-label="员工问答门户" @click="router.push('/chat')">
        <span class="pl-ico"><Icon name="sparkles" :size="14" /></span>
        <span>员工问答门户</span>
        <Icon name="external" :size="12" style="margin-left:auto;color:var(--blue-ink)" />
      </button>

      <div class="sidebar-status-row">
        <button type="button" class="status-pill-mini" :title="statusOpen ? '收起链路状态' : '查看服务链路状态'" @click="statusOpen = !statusOpen">
          <i class="dot" :class="{ off: !store.online }" />
          <span>{{ store.online ? '服务在线' : '服务离线' }}</span>
          <Icon :name="statusOpen ? 'chevron-down' : 'chevron-right'" :size="12" style="color:var(--muted-2)" />
        </button>
        <button type="button" class="icon-btn" style="width:28px;height:28px" :title="themeState.mode === 'dark' ? '切换浅色主题' : '切换暗夜主题'" :aria-label="themeState.mode === 'dark' ? '切换浅色主题' : '切换暗夜主题'" @click="toggleThemeMode">
          <Icon :name="themeState.mode === 'dark' ? 'sun' : 'moon'" :size="14" />
        </button>
      </div>

      <div v-show="statusOpen" class="service-chips">
        <span v-for="s in services" :key="s.id" class="service-chip" :title="s.meta || ''">
          <i class="dot" :class="{ off: !s.ok }" />{{ s.name }}
        </span>
      </div>

      <div class="sidebar-account" v-if="auth.user">
        <div class="sidebar-avatar">{{ (auth.user.display_name || auth.user.username).slice(0, 1) }}</div>
        <div class="sidebar-usertext">
          <div class="sidebar-username">{{ auth.user.display_name }}</div>
          <div class="sidebar-userrole">{{ auth.user.role === 'admin' ? '管理员' : '成员' }} · {{ auth.user.department || '—' }}</div>
        </div>
        <button type="button" class="icon-btn" style="width:26px;height:26px" title="修改密码" aria-label="修改密码" @click="pwdOpen = true"><Icon name="lock" :size="13" /></button>
        <button type="button" class="icon-btn" style="width:26px;height:26px" title="退出登录" aria-label="退出登录" @click="doLogout"><Icon name="logout" :size="13" /></button>
      </div>
    </div>
    <PasswordModal v-if="pwdOpen" @close="pwdOpen = false" />
  </aside>
</template>
