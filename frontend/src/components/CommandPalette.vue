<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Icon from './Icon.vue'
import { auth } from '../lib/auth.js'
import { themeState, toggleThemeMode } from '../lib/theme.js'

const router = useRouter()
const open = ref(false)
const query = ref('')
const activeIdx = ref(0)
const inputEl = ref(null)
const listEl = ref(null)

const PAGES = [
  { label: '总览看板', icon: 'home', path: '/admin/dashboard', kw: 'dashboard overview 看板 总览', admin: true },
  { label: '知识库管理', icon: 'folder', path: '/admin/kbs', kw: 'kb knowledge 知识库', admin: true },
  { label: '数据源管理', icon: 'link', path: '/admin/sources', kw: 'source 语雀 飞书 腾讯 数据源', admin: true },
  { label: '上传入库', icon: 'upload', path: '/admin/upload', kw: 'upload 上传 导入 入库', admin: true },
  { label: '文档管理', icon: 'files', path: '/admin/documents', kw: 'document 文档 标签', admin: true },
  { label: 'Chunk 管理', icon: 'layers', path: '/admin/chunks', kw: 'chunk 切分 边界 拆分', admin: true },
  { label: '检索调试', icon: 'search', path: '/admin/retrieval', kw: 'retrieval 检索 调试 bm25', admin: true },
  { label: '召回测试', icon: 'target', path: '/admin/recall-tests', kw: 'recall 召回 测试 命中率 黄金集', admin: true },
  { label: '日志与用量', icon: 'activity', path: '/admin/logs', kw: 'log 日志 审计 用量 反馈', admin: true },
  { label: '成员管理', icon: 'shield', path: '/admin/users', kw: 'user 成员 权限 用户', admin: true },
  { label: '模型配置', icon: 'cpu', path: '/admin/model-config', kw: 'model llm embedding 模型 配置', admin: true },
  { label: '开放 API', icon: 'key', path: '/admin/api-keys', kw: 'api key 开放 集成 token', admin: true },
  { label: '钉钉 / 飞书机器人', icon: 'chat', path: '/admin/im-bots', kw: 'im bot 飞书 钉钉 机器人 webhook', admin: true },
  { label: '品牌与外观', icon: 'sparkles', path: '/admin/branding', kw: 'brand theme 品牌 白标 主题色 外观', admin: true },
  { label: '员工问答门户', icon: 'chat', path: '/chat', kw: 'chat 问答 对话 助手' }
]

const ACTIONS = computed(() => [
  { label: themeState.mode === 'dark' ? '切换为浅色主题' : '切换为暗夜主题', icon: themeState.mode === 'dark' ? 'sun' : 'moon', action: 'theme', kw: 'theme dark light 主题 暗黑 浅色 切换' },
  { label: '新建对话', icon: 'plus', path: '/chat', kw: 'new chat 新建 对话' },
  { label: '上传文档', icon: 'upload', path: '/admin/upload', kw: 'upload 上传 文档', admin: true },
  { label: '运行召回测试', icon: 'target', path: '/admin/recall-tests', kw: 'run recall 运行 测试', admin: true },
  { label: '查看用量统计', icon: 'activity', path: '/admin/logs', kw: 'usage 用量 成本 token', admin: true }
])

const groups = computed(() => {
  const isAdmin = auth.user?.role === 'admin'
  const q = query.value.trim().toLowerCase()
  const match = it => (!it.admin || isAdmin) && (!q || it.label.toLowerCase().includes(q) || it.kw.toLowerCase().includes(q))
  const out = []
  const actions = ACTIONS.value.filter(match)
  const pages = PAGES.filter(match)
  if (actions.length) out.push({ name: '快捷操作', items: actions })
  if (pages.length) out.push({ name: '页面导航', items: pages })
  return out
})
const flat = computed(() => groups.value.flatMap(g => g.items))

function show() {
  if (!auth.user) return
  open.value = true
  query.value = ''
  activeIdx.value = 0
  nextTick(() => inputEl.value?.focus())
}
function hide() { open.value = false }
function run(item) {
  hide()
  if (item.action === 'theme') { toggleThemeMode(); return }
  if (item.path) router.push(item.path)
}
function scrollActive() {
  nextTick(() => {
    const el = listEl.value?.querySelector('.cmdk-item.active')
    el?.scrollIntoView({ block: 'nearest' })
  })
}
function onKey(e) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (!auth.user) return
    e.preventDefault()
    open.value ? hide() : show()
    return
  }
  if (!open.value) return
  if (e.key === 'Escape') { hide(); return }
  if (e.key === 'ArrowDown') { e.preventDefault(); activeIdx.value = Math.min(flat.value.length - 1, activeIdx.value + 1); scrollActive() }
  if (e.key === 'ArrowUp') { e.preventDefault(); activeIdx.value = Math.max(0, activeIdx.value - 1); scrollActive() }
  if (e.key === 'Enter' && flat.value[activeIdx.value]) { e.preventDefault(); run(flat.value[activeIdx.value]) }
}
function onOpenEvent() { show() }
onMounted(() => { window.addEventListener('keydown', onKey); window.addEventListener('cmdk-open', onOpenEvent) })
onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); window.removeEventListener('cmdk-open', onOpenEvent) })
watch(query, () => { activeIdx.value = 0 })
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="cmdk-backdrop" @click.self="hide">
      <div class="cmdk" role="dialog" aria-label="快速导航">
        <div class="cmdk-input">
          <Icon name="search" :size="16" />
          <input ref="inputEl" v-model="query" placeholder="搜索页面、命令或切换主题…" />
          <kbd>ESC</kbd>
        </div>
        <div ref="listEl" class="cmdk-list">
          <template v-for="g in groups" :key="g.name">
            <div class="cmdk-group">{{ g.name }}</div>
            <button v-for="it in g.items" :key="it.label" class="cmdk-item"
                    :class="{ active: flat.indexOf(it) === activeIdx }"
                    @click="run(it)" @mouseenter="activeIdx = flat.indexOf(it)">
              <span class="ci-ico"><Icon :name="it.icon" :size="14" /></span>
              {{ it.label }}
              <span class="ci-hint">{{ it.path || '立即执行' }}</span>
            </button>
          </template>
          <div v-if="!flat.length" class="cmdk-empty">没有匹配「{{ query }}」的页面或操作</div>
        </div>
        <div class="cmdk-foot">
          <span><kbd>↑</kbd><kbd>↓</kbd>选择</span>
          <span><kbd>↵</kbd>打开</span>
          <span><kbd>⌘</kbd><kbd>K</kbd>随时唤起</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>
