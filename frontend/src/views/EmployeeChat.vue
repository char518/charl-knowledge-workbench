<script setup>
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import MarkdownView from '../components/MarkdownView.vue'
import { api, streamChat, streamResearch, streamRegenerate, API_BASE } from '../lib/api.js'
import { applyResearchEvent, emptyResearch, researchFromMeta, researchStageIndex } from '../lib/research.js'
import ResearchTrail from '../components/ResearchTrail.vue'
import { fmtTime, fileBadge, renderSnippet, escapeHtml } from '../lib/format.js'
import { auth } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'
import { toast } from '../store.js'

const route = useRoute()
const router = useRouter()
const portal = inject('portal')

const sessions = ref([])
const active = ref(null)
const loadingSessions = ref(true)
const loadingSession = ref(false)
const input = ref('')
const topK = ref(0)
const useMemory = ref(true)
const researchMode = ref(false)
const scopeOpen = ref(false)
const scopeWrap = ref(null)
const filterKbIds = ref([])
const filterTags = ref([])
const availableTags = ref([])
const citePopover = ref(null)
let citeLeaveTimer = null
const streaming = ref(false)
const liveTrace = ref([])
const activeMsgId = ref(null)
const activeSource = ref(null)
const sessionQuery = ref('')
const showEvidence = ref(false)
const sidebarCollapsed = ref(false)
const deleting = ref(null)
const renaming = ref(null)
const renameTitle = ref('')
const previewOpen = ref(false)
const previewLoading = ref(false)
const previewData = ref(null)
const previewBodyEl = ref(null)
const chatScroll = ref(null)
const inputEl = ref(null)
const mobileSessions = ref(false)

// 需改进反馈原因浮层
const feedbackTargetId = ref(null)
const feedbackPreset = ref('')
const feedbackCustom = ref('')
const feedbackBusy = ref(false)
const FEEDBACK_PRESETS = ['答案不准确', '引用已过时', '未回答核心问题', '缺少关键细节']

let aborter = null
let aborted = false
let searchTimer = null

const defaultSuggestions = [
  { t: '规章制度', q: '请总结一下当前知识库中最核心的制度与审批流程？' },
  { t: '流程指引', q: '有哪些常见的操作规范或申请步骤需要特别注意？' },
  { t: '标准对比', q: '请帮我整理文档中的关键标准、时限或费用要求。' },
  { t: '快速概览', q: '当前知识库覆盖了哪些主题和主要文档？' }
]

const isAdmin = computed(() => auth.user?.role === 'admin')
const messages = computed(() => active.value?.messages || [])
const selectedKb = computed(() => portal.knowledgeBases.find(k => k.id === portal.selectedKbId) || null)
const activeKbIds = computed(() => active.value?.kb_ids || [])
const activeKbName = computed(() => {
  const ids = activeKbIds.value
  const fallback = selectedKb.value ? selectedKb.value.name : '全部已授权知识库'
  if (!active.value?.id || !ids.length) return fallback
  if (portal.knowledgeBases.length && ids.length >= portal.knowledgeBases.length) return '全部已授权知识库'
  const names = ids.map(id => portal.knowledgeBases.find(k => k.id === id)?.name).filter(Boolean)
  return names.length ? names.join('、') : fallback
})
const kbSwitchHint = computed(() => {
  if (!active.value?.id || !portal.selectedKbId) return ''
  const ids = activeKbIds.value
  if (!ids.length || ids.includes(portal.selectedKbId)) return ''
  return `新对话将使用「${selectedKb.value?.name || '所选知识库'}」`
})
const suggestions = computed(() => {
  const qs = selectedKb.value?.sample_questions || []
  if (qs.length) return qs.slice(0, 4).map((q, i) => ({ t: ['推荐问题', '常见问题', '热门问题', '你知道吗'][i] || '推荐', q }))
  return defaultSuggestions
})
const sessionPage = ref(1)
const sessionHasMore = ref(false)
const groupedSessions = computed(() => {
  const list = sessions.value
  const today = [], yesterday = [], earlier = []
  const now = new Date()
  const y = new Date(now); y.setDate(now.getDate() - 1)
  for (const s of list) {
    const d = new Date(s.updated_at)
    if (d.toDateString() === now.toDateString()) today.push(s)
    else if (d.toDateString() === y.toDateString()) yesterday.push(s)
    else earlier.push(s)
  }
  return [{ label: '今天', items: today }, { label: '昨天', items: yesterday }, { label: '更早', items: earlier }].filter(g => g.items.length)
})
const activeMsg = computed(() => messages.value.find(m => m.id === activeMsgId.value) || [...messages.value].reverse().find(m => m.role === 'assistant'))
const activeSources = computed(() => activeMsg.value?.meta?.sources || [])
const hasCitedMeta = computed(() => Array.isArray(activeMsg.value?.meta?.citedNumbers))
function isCited(s) { return (activeMsg.value?.meta?.citedNumbers || []).includes(s.n) }
function isMsgCited(m, n) { return (m?.meta?.citedNumbers || []).includes(n) }

const streamStages = computed(() => {
  const pending = messages.value.find(m => m.streaming)
  const rs = pending?.meta?.research
  if (rs) {
    const labels = ['规划拆解', '多轮检索', '评估补检', '生成报告']
    const idx = researchStageIndex(rs)
    return labels.map((label, i) => ({ label, state: i < idx ? 'done' : i === idx ? 'active' : 'idle' }))
  }
  const labels = ['理解问题', '检索知识库', '整理参考资料', '生成回答']
  const done = liveTrace.value.length
  return labels.map((label, i) => ({ label, state: i < done ? 'done' : i === done ? 'active' : 'idle' }))
})
const debug = computed(() => isAdmin.value && portal.debug)
const totalDocs = computed(() => (portal.knowledgeBases || []).reduce((a, k) => a + (k.doc_count || 0), 0))
const kbNameById = id => portal.knowledgeBases.find(k => k.id === id)?.name || id
const activeFilterCount = computed(() => filterKbIds.value.length + filterTags.value.length)

function onDocClick(e) {
  if (scopeOpen.value && scopeWrap.value && !scopeWrap.value.contains(e.target)) {
    scopeOpen.value = false
  }
}
function onGlobalKey(e) {
  if (e.key === 'Escape' && scopeOpen.value) scopeOpen.value = false
}

onMounted(async () => {
  document.addEventListener('click', onDocClick)
  window.addEventListener('keydown', onGlobalKey)
  await loadSessions()
  loadTags()
  const sid = route.params.sessionId
  if (sid) await openSession(sid)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  window.removeEventListener('keydown', onGlobalKey)
  clearTimeout(citeLeaveTimer)
  clearTimeout(searchTimer)
  if (aborter) { aborted = true; aborter.abort() }
})

watch(() => portal.selectedKbId, () => {
  filterKbIds.value = []
  filterTags.value = []
  loadTags()
})
watch(filterKbIds, () => { loadTags() }, { deep: true })

async function loadTags() {
  try {
    const scope = scopeKbIds()
    const data = await api.kbTags(scope)
    availableTags.value = data.tags || []
    const valid = new Set(availableTags.value.map(t => t.tag))
    filterTags.value = filterTags.value.filter(t => valid.has(t))
  } catch { availableTags.value = [] }
}
function toggleFilterKb(id) {
  const idx = filterKbIds.value.indexOf(id)
  if (idx >= 0) filterKbIds.value.splice(idx, 1)
  else filterKbIds.value.push(id)
}
function toggleFilterTag(tag) {
  const idx = filterTags.value.indexOf(tag)
  if (idx >= 0) filterTags.value.splice(idx, 1)
  else filterTags.value.push(tag)
}
function clearScopeFilters() {
  filterKbIds.value = []
  filterTags.value = []
}

watch(() => route.params.sessionId, async id => {
  if (streaming.value) return
  if (id && id !== active.value?.id) await openSession(id)
  else if (!id && active.value) newChat(false)
})

async function loadSessions(reset = true) {
  loadingSessions.value = true
  try {
    const page = reset ? 1 : sessionPage.value + 1
    const data = await api.sessions({ page, pageSize: 50, q: sessionQuery.value.trim() })
    const list = data.sessions || []
    sessions.value = reset ? list : [...sessions.value, ...list]
    sessionPage.value = page
    sessionHasMore.value = !!data.hasMore
  } catch (e) { toast(e.message, 'error') }
  finally { loadingSessions.value = false }
}
watch(sessionQuery, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => loadSessions(true), 300)
})
async function openSession(id) {
  if (streaming.value) return
  loadingSession.value = true
  try {
    const { session } = await api.session(id)
    active.value = session
    const last = [...session.messages].reverse().find(m => m.role === 'assistant')
    activeMsgId.value = last?.id || null
    activeSource.value = null
    feedbackTargetId.value = null
    mobileSessions.value = false
    await scrollBottom()
  } catch (e) {
    toast(e.message, 'error')
    if (e.status === 404) router.replace('/chat')
  } finally {
    loadingSession.value = false
    await scrollBottom()
  }
}
function newChat(changeRoute = true) {
  if (streaming.value) return toast('回答生成中，请先停止', 'error')
  active.value = null
  activeMsgId.value = null
  activeSource.value = null
  feedbackTargetId.value = null
  liveTrace.value = []
  input.value = ''
  mobileSessions.value = false
  if (changeRoute && route.params.sessionId) router.replace('/chat')
  nextTick(() => { if (inputEl.value) inputEl.value.style.height = 'auto'; inputEl.value?.focus() })
}
function useSuggestion(q, autoSend = false) {
  input.value = q
  nextTick(() => {
    onInput()
    inputEl.value?.focus()
    if (autoSend && !streaming.value) send()
  })
}

function scopeKbIds() {
  if (filterKbIds.value.length) return [...filterKbIds.value]
  if (active.value?.id && (active.value.kb_ids || []).length) return [...active.value.kb_ids]
  return portal.selectedKbId ? [portal.selectedKbId] : []
}
function sendKbIds() {
  if (filterKbIds.value.length) return [...filterKbIds.value]
  if (active.value?.id && (active.value.kb_ids || []).length) return [...active.value.kb_ids]
  return portal.selectedKbId ? [portal.selectedKbId] : []
}

async function send() {
  const text = input.value.trim()
  if (!text || streaming.value) return
  scopeOpen.value = false
  feedbackTargetId.value = null
  if (!active.value) active.value = { id: null, title: text.slice(0, 40), messages: [], message_count: 0 }
  const now = new Date().toISOString()
  active.value.messages.push({ id: 'u_' + Date.now(), role: 'user', content: text, created_at: now, meta: {} })
  const isResearch = researchMode.value
  const pending = { id: 'pending_' + Date.now(), role: 'assistant', content: '', created_at: now, streaming: true, meta: { sources: [], trace: [], confidence: 0, generator: 'extractive', ...(isResearch ? { research: emptyResearch() } : {}) } }
  active.value.messages.push(pending)
  activeMsgId.value = pending.id
  input.value = ''
  nextTick(() => { if (inputEl.value) inputEl.value.style.height = 'auto' })
  streaming.value = true
  liveTrace.value = []
  activeSource.value = null
  aborted = false
  aborter = new AbortController()
  let sid = active.value.id
  await scrollBottom()
  try {
    const streamFn = isResearch ? streamResearch : streamChat
    const foldResearch = (ev, d) => {
      pending.meta.research = applyResearchEvent(pending.meta.research || emptyResearch(), ev, d)
      if (nearBottom()) scrollBottom()
    }
    await streamFn({
      sessionId: sid, message: text, topK: topK.value || undefined,
      kbIds: sendKbIds(), tags: filterTags.value.length ? [...filterTags.value] : undefined,
      useMemory: useMemory.value
    }, {
      suggestions: d => { pending.meta.suggestions = d.suggestions || []; if (nearBottom()) scrollBottom() },
      research_plan: d => foldResearch('research_plan', d),
      research_round: d => foldResearch('research_round', d),
      research_reflection: d => foldResearch('research_reflection', d),
      session: d => {
        sid = d.sessionId
        if (active.value.id !== sid) active.value.id = sid
        if (!sessions.value.some(s => s.id === sid)) sessions.value.unshift({ id: sid, title: text.slice(0, 40), message_count: 0, updated_at: now })
        if (route.params.sessionId !== sid) router.replace(`/chat/${sid}`)
      },
      trace: d => { liveTrace.value.push(d); pending.meta.trace = [...liveTrace.value]; if (nearBottom()) scrollBottom() },
      sources: d => {
        pending.meta.sources = d.sources || []
        pending.meta.confidence = d.confidence
        pending.meta.rewrittenQuery = d.rewrittenQuery
        pending.meta.intent = d.intent
        pending.meta.highlightTerms = d.terms || []
        pending.meta.kbConfig = d.kbConfig || pending.meta.kbConfig
        if (pending.meta.research) foldResearch('sources', d)
        scrollBottom()
      },
      delta: d => { pending.content += d.text; if (nearBottom()) scrollBottom() },
      done: d => {
        pending.id = d.messageId
        pending.streaming = false
        if (typeof d.answer === 'string' && d.answer) pending.content = d.answer
        pending.meta = {
          ...pending.meta, sources: d.sources, trace: d.trace, usage: d.usage, latencyMs: d.latencyMs,
          retrievalMs: d.retrievalMs, confidence: d.confidence, generator: d.generator, model: d.model,
          citedNumbers: d.citedNumbers || [],
          suggestions: d.suggestions || pending.meta.suggestions || [],
          highlightTerms: d.highlightTerms || pending.meta.highlightTerms || [],
          kbConfig: d.kbConfig || pending.meta.kbConfig,
          research: d.research ? researchFromMeta({ research: d.research }) : pending.meta.research
        }
        activeMsgId.value = d.messageId
        loadSessions()
      },
      error: d => {
        pending.streaming = false
        pending.content = `> 回答失败：${d.error || '服务暂时不可用'}\n\n请稍后重试。`
        toast(d.error || '回答失败', 'error')
      }
    }, aborter.signal)
  } catch (e) {
    if (e.name === 'AbortError') {
      pending.streaming = false
      pending.content = (pending.content ? pending.content + '\n\n' : '> ') + '已停止生成。'
      toast('已停止生成', 'info', '已中断')
    } else {
      pending.streaming = false
      pending.content = `> 回答失败：${e.message}\n\n请稍后重试。`
      toast(e.message, 'error')
    }
  } finally {
    streaming.value = false
    aborter = null
    if (sid && !aborted) {
      try {
        const { session } = await api.session(sid)
        active.value = session
        const last = [...session.messages].reverse().find(m => m.role === 'assistant')
        activeMsgId.value = last?.id || activeMsgId.value
      } catch {}
    }
    loadSessions()
    scrollBottom()
  }
}
function stop() { aborted = true; aborter?.abort() }
function nearBottom() { const el = chatScroll.value; return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 160 }
async function scrollBottom() { await nextTick(); const el = chatScroll.value; if (el) el.scrollTop = el.scrollHeight }
function onInput() {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(140, el.scrollHeight) + 'px'
}
function onKey(e) { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send() } }
function selectMessage(m) { if (m.role !== 'assistant') return; activeMsgId.value = m.id; activeSource.value = null }
function selectCite(n, msg) {
  activeMsgId.value = msg.id
  activeSource.value = n
  showEvidence.value = true
  nextTick(() => document.getElementById('source-' + n)?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
}
function onCiteHover({ n, rect }, msg) {
  clearTimeout(citeLeaveTimer)
  const sources = msg?.meta?.sources || []
  const src = sources.find(s => s.n === n)
  if (!src) { citePopover.value = null; return }
  const popW = 320
  const left = Math.min(Math.max(12, rect.left + rect.width / 2 - popW / 2), window.innerWidth - popW - 12)
  const placeAbove = rect.bottom + 210 > window.innerHeight && rect.top > 220
  const style = placeAbove
    ? { left: left + 'px', bottom: (window.innerHeight - rect.top + 8) + 'px' }
    : { left: left + 'px', top: (rect.bottom + 8) + 'px' }
  citePopover.value = { source: src, style, msgId: msg.id, terms: msg?.meta?.highlightTerms || [] }
}
function onCiteLeave() {
  clearTimeout(citeLeaveTimer)
  citeLeaveTimer = setTimeout(() => { citePopover.value = null }, 180)
}
function keepCitePopover() { clearTimeout(citeLeaveTimer) }
function clickCitePopover() {
  if (!citePopover.value) return
  const { source, msgId } = citePopover.value
  citePopover.value = null
  const msg = messages.value.find(m => m.id === msgId)
  if (msg) selectCite(source.n, msg)
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('回答已复制', 'success') }
  catch { toast('复制失败，请手动选择文本', 'error') }
}
async function submitFeedback(m, rating, reason = '') {
  if (!m.id || String(m.id).startsWith('pending')) return
  if (rating === -1 && !reason && feedbackTargetId.value !== m.id) {
    feedbackTargetId.value = m.id
    feedbackPreset.value = ''
    feedbackCustom.value = ''
    return
  }
  feedbackBusy.value = true
  try {
    await api.feedback(m.id, { rating, reason })
    m.feedback = { rating, reason }
    feedbackTargetId.value = null
    toast(rating === 1 ? '感谢反馈：有帮助' : '感谢反馈，我们会持续优化知识库', 'success')
  } catch (e) { toast(e.message, 'error') }
  finally { feedbackBusy.value = false }
}
function sendNegativeFeedback(m) {
  const parts = [feedbackPreset.value, feedbackCustom.value.trim()].filter(Boolean)
  submitFeedback(m, -1, parts.join('：') || '需改进')
}
async function regenerate(m) {
  if (!m.id || streaming.value) return
  streaming.value = true
  liveTrace.value = []
  activeMsgId.value = m.id
  const prevContent = m.content
  const prevMeta = JSON.parse(JSON.stringify(m.meta || {}))
  m.content = ''
  m.meta = { ...m.meta, sources: [], suggestions: [] }
  m.streaming = true
  aborted = false
  aborter = new AbortController()
  try {
    await streamRegenerate(m.id, {
      trace: d => { liveTrace.value.push(d); m.meta.trace = [...liveTrace.value] },
      sources: d => {
        m.meta = {
          ...m.meta,
          sources: d.sources || [],
          confidence: d.confidence,
          rewrittenQuery: d.rewrittenQuery,
          intent: d.intent,
          highlightTerms: d.terms || [],
          kbConfig: d.kbConfig || m.meta.kbConfig
        }
      },
      delta: d => { m.content += d.text; if (nearBottom()) scrollBottom() },
      suggestions: d => { m.meta.suggestions = d.suggestions || [] },
      done: d => {
        m.streaming = false
        if (typeof d.answer === 'string' && d.answer) m.content = d.answer
        m.meta = {
          ...m.meta, sources: d.sources, trace: d.trace, usage: d.usage,
          latencyMs: d.latencyMs, retrievalMs: d.retrievalMs, confidence: d.confidence,
          generator: d.generator, model: d.model, citedNumbers: d.citedNumbers || [],
          suggestions: d.suggestions || m.meta.suggestions || [],
          highlightTerms: d.highlightTerms || m.meta.highlightTerms || [],
          kbConfig: d.kbConfig || m.meta.kbConfig
        }
        toast('回答已重新生成', 'success')
      },
      error: d => {
        m.streaming = false
        m.content = prevContent
        m.meta = prevMeta
        toast(d.error || '重新生成失败', 'error')
      }
    }, aborter.signal)
  } catch (e) {
    m.streaming = false
    if (e.name === 'AbortError') {
      m.content = (m.content ? m.content + '\n\n' : '> ') + '已停止生成。'
      toast('已停止生成', 'info', '已中断')
    } else {
      m.content = prevContent
      m.meta = prevMeta
      toast(e.message, 'error')
    }
  } finally {
    streaming.value = false
    aborter = null
    loadSessions()
  }
}
async function renameSession() {
  if (!renaming.value) return
  const title = renameTitle.value.trim()
  if (!title) return toast('请输入会话名称', 'error')
  try {
    const { session } = await api.renameSession(renaming.value.id, title)
    const i = sessions.value.findIndex(s => s.id === renaming.value.id)
    if (i >= 0) sessions.value[i].title = session.title
    if (active.value?.id === renaming.value.id) active.value.title = session.title
    renaming.value = null
  } catch (e) { toast(e.message, 'error') }
}
async function removeSession() {
  if (!deleting.value) return
  try {
    await api.removeSession(deleting.value.id)
    sessions.value = sessions.value.filter(s => s.id !== deleting.value.id)
    if (active.value?.id === deleting.value.id) newChat()
    deleting.value = null
    toast('会话已删除', 'success')
  } catch (e) { toast(e.message, 'error') }
}
function kbConfigText(c) {
  if (!c) return ''
  const src = { request: '请求覆盖', kb: '知识库自定义', default: '全局默认' }[c.source] || '全局默认'
  return `${c.mode || 'hybrid'} · TopK ${c.topK ?? 8} · 阈值 ${c.minScore ?? 0} · QA 直返 ${c.qaDirectReply ? '开' : '关'}（${src}）`
}
function sourceBadge(s) {
  const t = s.sourceType || 'upload'
  if (t === 'yuque') return { label: '语雀', cls: 'violet' }
  if (t === 'feishu') return { label: '飞书', cls: 'blue' }
  if (t === 'tencent_docs') return { label: '腾讯文档', cls: 'green' }
  const b = fileBadge(s.ext)
  return { label: b.label, cls: b.tone === 'red' ? 'red' : b.tone === 'blue' ? 'blue' : b.tone === 'violet' ? 'violet' : 'gray' }
}

const previewHtml = computed(() => {
  const raw = previewData.value?.text || ''
  const needle = (previewData.value?.snippet || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)
  if (!needle || needle.length < 8) return escapeHtml(raw)
  const idx = raw.indexOf(needle.slice(0, 28))
  if (idx < 0) return escapeHtml(raw)
  const end = Math.min(raw.length, idx + Math.max(needle.length, 140))
  return `${escapeHtml(raw.slice(0, idx))}<mark id="preview-hit" class="doc-preview-mark">${escapeHtml(raw.slice(idx, end))}</mark>${escapeHtml(raw.slice(end))}`
})

async function openPreview(s) {
  if (s.sourceUrl) { window.open(s.sourceUrl, '_blank', 'noopener'); return }
  previewOpen.value = true
  previewLoading.value = true
  previewData.value = null
  try {
    const data = await api.documentPreview(s.docId)
    if (data.fileUrl && data.fileUrl.startsWith('/')) data.fileUrl = API_BASE + data.fileUrl
    previewData.value = { ...data, page: s.page || 1, snippet: s.snippet || '' }
    nextTick(() => {
      previewBodyEl.value?.querySelector('#preview-hit')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  } catch (e) { toast(e.message, 'error'); previewOpen.value = false }
  finally { previewLoading.value = false }
}
</script>

<template>
  <div class="portal-chat chat-shell" :class="{ 'show-evidence': showEvidence, 'show-sessions': mobileSessions, 'sidebar-collapsed': sidebarCollapsed }">
    <div v-if="mobileSessions" class="mobile-chat-backdrop" @click="mobileSessions = false" />
    <div v-if="showEvidence" class="mobile-evidence-backdrop" @click="showEvidence = false" />

    <aside class="sessions-pane">
      <div class="pane-head">
        <div class="pane-title">
          <h2>历史会话</h2><span class="count-pill">{{ sessions.length }}</span>
          <button class="icon-btn pane-close" aria-label="关闭会话列表" @click="mobileSessions = false"><Icon name="x" :size="15" /></button>
        </div>
        <button class="btn primary new-chat" @click="newChat()"><Icon name="plus" :size="14" />新建对话</button>
      </div>
      <div class="session-search">
        <div class="search-box">
          <Icon name="search" :size="14" />
          <input v-model="sessionQuery" class="input" placeholder="搜索历史会话" />
          <button v-if="sessionQuery" class="search-clear" aria-label="清空搜索" @click="sessionQuery = ''"><Icon name="x" :size="12" /></button>
        </div>
      </div>
      <div class="session-scroll">
        <div v-if="loadingSessions" style="padding:8px"><div v-for="i in 5" :key="i" class="skeleton" style="height:52px;margin-bottom:6px" /></div>
        <template v-else>
          <div v-for="g in groupedSessions" :key="g.label">
            <div class="session-date">{{ g.label }}</div>
            <div v-for="s in g.items" :key="s.id" class="chat-session" :class="{ active: active?.id === s.id }"
                 role="button" tabindex="0" @click="openSession(s.id)" @keydown.enter="openSession(s.id)">
              <div class="cs-title">{{ s.title }}</div>
              <div class="cs-meta"><span>{{ s.message_count }} 条</span><span>·</span><span>{{ fmtTime(s.updated_at) }}</span></div>
              <div class="cs-actions">
                <button class="icon-btn" title="重命名" aria-label="重命名会话" @click.stop="renaming = s; renameTitle = s.title"><Icon name="edit" :size="12" /></button>
                <button class="icon-btn" title="删除" aria-label="删除会话" @click.stop="deleting = s"><Icon name="trash" :size="12" /></button>
              </div>
            </div>
          </div>
          <div v-if="!groupedSessions.length" class="empty-soft" style="margin:8px">还没有历史会话</div>
          <button v-if="sessionHasMore" class="btn sm ghost" style="width:100%;margin-top:6px" :disabled="loadingSessions" @click="loadSessions(false)">
            <span v-if="loadingSessions" class="spin" />加载更多会话
          </button>
        </template>
      </div>
    </aside>

    <section class="chat-pane">
      <header class="chat-head">
        <button class="icon-btn mobile-menu-btn" aria-label="打开会话列表" @click="mobileSessions = true"><Icon name="menu" :size="17" /></button>
        <button class="icon-btn desktop-sidebar-btn" :title="sidebarCollapsed ? '展开历史会话' : '收起历史会话'" :aria-label="sidebarCollapsed ? '展开历史会话' : '收起历史会话'" @click="sidebarCollapsed = !sidebarCollapsed">
          <Icon name="panel-left" :size="16" />
        </button>
        <div class="title">
          <h2>{{ active?.title || '新的对话' }}</h2>
          <div class="meta">
            <span>{{ activeKbName }}</span><span>·</span>
            <span style="display:inline-flex;align-items:center;gap:5px"><i class="dot" />就绪</span>
            <template v-if="kbSwitchHint"><span>·</span><span class="kb-switch-hint">{{ kbSwitchHint }}</span></template>
          </div>
        </div>
        <button class="btn sm" :class="showEvidence ? 'soft' : 'ghost'" @click="showEvidence = !showEvidence">
          <Icon name="panel-right" :size="14" />
          <span class="label">参考来源<template v-if="activeSources.length"> ({{ activeSources.length }})</template></span>
        </button>
        <button class="btn sm chat-new-top" aria-label="新建对话" @click="newChat()"><Icon name="plus" :size="14" /><span class="label">新对话</span></button>
      </header>

      <div ref="chatScroll" class="chat-scroll">
        <div class="chat-column">
        <div v-if="loadingSession" style="padding:20px"><div v-for="i in 3" :key="i" class="skeleton" style="height:100px;margin-bottom:16px;border-radius:14px" /></div>
        <div v-else-if="!messages.length" class="chat-empty">
          <div class="empty-orb"><Icon name="sparkles" :size="26" /></div>
          <h2>您好，我是{{ BRAND.portalName }}</h2>
          <p>
            {{ selectedKb ? `当前聚焦「${selectedKb.name}」，我将基于该知识库作答并附带可核查来源。` : '我将从您已授权的全部知识库中查找答案，并标明每一处引用来源。' }}
          </p>
          <div v-if="!totalDocs" class="form-hint" style="margin:14px 0;padding:12px 14px;background:var(--amber-soft);border:1px solid var(--amber-border);border-radius:12px;color:var(--amber-ink)">
            当前知识库还没有可用文档，暂时无法回答业务问题。请联系管理员上传制度/产品文档，或配置在线数据源同步后再试。
          </div>
          <div v-else class="suggest-grid">
            <button v-for="s in suggestions" :key="s.q" class="suggest-card" @click="useSuggestion(s.q, false)">
              <b>{{ s.t }} <Icon name="arrow-right" :size="12" style="color:var(--muted-2)" /></b>
              <span>{{ s.q }}</span>
            </button>
          </div>
          <div class="empty-stats">
            <span><b>{{ selectedKb ? selectedKb.doc_count : portal.knowledgeBases.reduce((a, k) => a + (k.doc_count || 0), 0) }}</b> 份可查文档</span>
            <span><b>{{ selectedKb ? selectedKb.chunk_count : portal.knowledgeBases.reduce((a, k) => a + (k.chunk_count || 0), 0) }}</b> 个知识片段</span>
          </div>
        </div>

        <template v-else>
          <div v-for="m in messages" :key="m.id" class="msg-row" :class="m.role">
            <div v-if="m.role === 'assistant'" class="msg-avatar"><Icon name="sparkles" :size="14" /></div>
            <div class="msg-body">
              <div v-if="m.role === 'user'" class="msg-user-bubble">{{ m.content }}</div>
              <div v-else class="msg-assistant-card" @click="selectMessage(m)">
                <ResearchTrail v-if="m.meta?.research" :state="m.meta.research" :streaming="!!m.streaming" />
                <div v-if="m.streaming" class="live-steps">
                  <span v-for="s in streamStages" :key="s.label" class="live-step" :class="s.state">
                    <span v-if="s.state === 'active'" class="spin" />
                    <Icon v-else-if="s.state === 'done'" name="check" :size="10" />
                    {{ s.label }}
                  </span>
                </div>
                <MarkdownView v-if="m.content" :text="m.content" @cite="n => selectCite(n, m)" @cite-hover="payload => onCiteHover(payload, m)" @cite-leave="onCiteLeave" />
                <span v-if="m.streaming" class="typing-cursor" />

                <!-- Perplexity 风格行内参考来源条 -->
                <div v-if="!m.streaming && m.meta?.sources?.length" class="inline-sources" @click.stop>
                  <div class="inline-sources-head">
                    <span style="display:inline-flex;align-items:center;gap:5px"><Icon name="link" :size="12" />参考来源（{{ m.meta.sources.length }}）</span>
                    <button v-if="m.meta.sources.length > 4" class="btn xs ghost" @click="activeMsgId = m.id; showEvidence = true">查看全部 →</button>
                  </div>
                  <div class="inline-sources-grid">
                    <button v-for="s in m.meta.sources.slice(0, 4)" :key="s.chunkId + s.n" type="button"
                            class="inline-src-card" :class="{ cited: isMsgCited(m, s.n) }"
                            @click="selectCite(s.n, m)">
                      <span class="inline-src-n">{{ s.n }}</span>
                      <div class="inline-src-info">
                        <div class="inline-src-name">{{ s.docName }}</div>
                        <div class="inline-src-meta">{{ sourceBadge(s).label }}<template v-if="s.page"> · p.{{ s.page }}</template><template v-if="s.section"> · {{ s.section }}</template></div>
                      </div>
                    </button>
                  </div>
                </div>

                <div v-if="!m.streaming && m.content" class="msg-foot">
                  <div class="msg-foot-meta">
                    <span class="msg-status"><i class="conf-dot" />回答完成</span>
                    <span v-if="m.meta?.research" class="badge violet" style="font-size:10px;padding:1px 6px">深度研究</span>
                    <span v-if="debug">{{ m.meta?.generator === 'llm' ? 'LLM 生成' : m.meta?.generator === 'qa_direct' ? 'QA 直接回复' : m.meta?.generator === 'guard' ? '安全拦截' : '本地抽取' }}</span>
                    <span v-if="debug && m.meta?.kbConfig">{{ kbConfigText(m.meta.kbConfig) }}</span>
                    <span v-if="debug && m.meta?.usage">{{ m.meta.usage.totalTokens }} tokens</span>
                    <span v-if="debug && m.meta?.latencyMs">{{ m.meta.latencyMs }} ms<span v-if="m.meta?.retrievalMs">（检索 {{ m.meta.retrievalMs }} ms）</span></span>
                    <span v-if="debug && m.meta?.confidence">置信度 {{ Math.round(m.meta.confidence * 100) }}%</span>
                  </div>
                  <div class="msg-foot-actions">
                    <button @click.stop="copy(m.content)"><Icon name="copy" :size="12" />复制</button>
                    <button v-if="!m.meta?.research" :disabled="streaming" @click.stop="regenerate(m)"><Icon name="refresh" :size="12" />重新生成</button>
                    <button :class="{ 'fb-active': (m.feedback?.rating || m.meta?.feedback) === 1 }" @click.stop="submitFeedback(m, 1)"><Icon name="thumbs-up" :size="12" />有帮助</button>
                    <button :class="{ 'fb-active bad': (m.feedback?.rating || m.meta?.feedback) === -1 || feedbackTargetId === m.id }" @click.stop="submitFeedback(m, -1)"><Icon name="thumbs-down" :size="12" />需改进</button>
                    <button @click.stop="activeMsgId = m.id; showEvidence = true"><Icon name="link" :size="12" />来源 ({{ m.meta?.sources?.length || 0 }})</button>
                    <button v-if="debug" @click.stop="activeMsgId = m.id; m._showTrace = !m._showTrace"><Icon name="activity" :size="12" />检索过程</button>
                  </div>
                </div>

                <!-- 需改进原因微交互 -->
                <div v-if="feedbackTargetId === m.id" class="fb-reason-box" @click.stop>
                  <div style="display:flex;align-items:center;justify-content:space-between;font-size:12px;font-weight:600;color:var(--ink)">
                    <span>告诉我们哪里需要改进（可选）</span>
                    <button class="icon-btn" style="width:24px;height:24px" aria-label="关闭" @click="feedbackTargetId = null"><Icon name="x" :size="12" /></button>
                  </div>
                  <div class="fb-reason-chips">
                    <button v-for="p in FEEDBACK_PRESETS" :key="p" type="button" class="fb-reason-chip" :class="{ active: feedbackPreset === p }" @click="feedbackPreset = feedbackPreset === p ? '' : p">{{ p }}</button>
                  </div>
                  <div style="display:flex;gap:8px">
                    <input v-model="feedbackCustom" class="input" style="height:32px;font-size:12px" placeholder="补充期望答案或说明问题…" @keydown.enter="sendNegativeFeedback(m)" />
                    <button class="btn sm danger" :disabled="feedbackBusy" @click="sendNegativeFeedback(m)">提交反馈</button>
                  </div>
                </div>

                <div v-if="!m.streaming && m.meta?.suggestions?.length" class="followups" @click.stop>
                  <span class="followups-label"><Icon name="sparkles" :size="11" />继续追问</span>
                  <button v-for="q in m.meta.suggestions" :key="q" class="followup-chip" @click="useSuggestion(q, true)">{{ q }}</button>
                </div>
                <div v-if="debug && m._showTrace" class="trace-box" @click.stop>
                  <div class="trace-head"><Icon name="activity" :size="12" />Agent 链路（管理员调试）</div>
                  <div v-for="(t, i) in m.meta?.trace || []" :key="i" class="trace-item">
                    <span class="ti-ico"><Icon :name="t.kind === 'tool' ? 'database' : 'target'" :size="10" /></span>
                    <div class="ti-main"><b>{{ t.label || t.name }}</b><span v-if="t.ms" style="margin-left:6px">{{ t.ms }} ms</span><div class="ti-detail">{{ t.summary || t.detail }}</div>
                      <div v-if="t.kbConfig" class="ti-detail">生效配置：{{ kbConfigText(t.kbConfig) }}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </template>
        </div>
      </div>

      <div class="composer-wrap">
        <div class="composer-inner">
          <div v-if="activeFilterCount" class="active-scope-bar">
            <span style="font-size:11px;color:var(--muted)">已限定：</span>
            <span v-for="id in filterKbIds" :key="id" class="active-scope-chip">
              <Icon name="folder" :size="10" />{{ kbNameById(id) }}
              <button type="button" aria-label="移除知识库" @click="toggleFilterKb(id)"><Icon name="x" :size="10" /></button>
            </span>
            <span v-for="t in filterTags" :key="t" class="active-scope-chip">
              #{{ t }}
              <button type="button" aria-label="移除标签" @click="toggleFilterTag(t)"><Icon name="x" :size="10" /></button>
            </span>
            <button type="button" class="btn xs ghost" @click="clearScopeFilters">清空</button>
          </div>

          <div class="composer" :class="{ 'research-on': researchMode }">
            <textarea ref="inputEl" v-model="input" rows="1" :placeholder="researchMode ? '深度研究：输入复杂问题，将拆解子问题、多轮取证并输出研究报告…' : '向知识助手提问，例如：某个制度的标准或流程是什么？'" @input="onInput" @keydown="onKey" />
            <div class="composer-foot">
              <div ref="scopeWrap" class="scope-popover-wrap">
                <button type="button" class="mini-toggle" :class="{ on: scopeOpen || activeFilterCount > 0 }" title="筛选知识库与标签" @click="scopeOpen = !scopeOpen">
                  <Icon name="filter" :size="12" />
                  <span class="label">范围<template v-if="activeFilterCount"> ({{ activeFilterCount }})</template></span>
                </button>
                <div v-if="scopeOpen" class="scope-popover">
                  <div class="scope-pop-head">
                    <b>限定检索范围</b>
                    <div style="display:flex;gap:6px">
                      <button v-if="activeFilterCount" type="button" class="btn xs ghost" @click="clearScopeFilters">清空</button>
                      <button type="button" class="icon-btn" style="width:24px;height:24px" aria-label="关闭" @click="scopeOpen = false"><Icon name="x" :size="13" /></button>
                    </div>
                  </div>
                  <div class="scope-pop-label">知识库（{{ active?.id ? '不选则沿用当前会话绑定库' : '不选则跟随顶部知识库' }}）</div>
                  <div class="scope-chips">
                    <button v-for="kb in portal.knowledgeBases" :key="kb.id" type="button" class="scope-chip" :class="{ active: filterKbIds.includes(kb.id) }" @click="toggleFilterKb(kb.id)">
                      {{ kb.name }}
                    </button>
                    <span v-if="!portal.knowledgeBases.length" class="form-hint">暂无可选知识库</span>
                  </div>
                  <div class="scope-pop-label">文档标签（多选 AND 过滤）</div>
                  <div class="scope-chips">
                    <button v-for="t in availableTags" :key="t.tag" type="button" class="scope-chip" :class="{ active: filterTags.includes(t.tag) }" @click="toggleFilterTag(t.tag)">
                      {{ t.tag }} <span class="scope-count">{{ t.count }}</span>
                    </button>
                    <span v-if="!availableTags.length" class="form-hint">当前范围暂无文档标签</span>
                  </div>
                </div>
              </div>
              <button type="button" class="mini-toggle" :class="{ on: researchMode }" :title="researchMode ? '深度研究已开启：多轮自主检索 + 报告级回答' : '开启深度研究：多轮自主检索 + 报告级回答'" @click="researchMode = !researchMode"><Icon name="wand" :size="12" /><span class="label">深度研究</span></button>
              <button type="button" class="mini-toggle" :class="{ on: useMemory }" :title="useMemory ? '会话记忆已开启' : '会话记忆已关闭'" @click="useMemory = !useMemory"><Icon name="cpu" :size="12" /><span class="label">记忆 {{ useMemory ? '开' : '关' }}</span></button>
              <select v-model.number="topK" class="mini-select topk-select" title="参考片段数量（跟随配置时使用知识库级检索配置）"><option :value="0">参考 · 跟随配置</option><option :value="4">参考 4 条</option><option :value="8">参考 8 条</option><option :value="12">参考 12 条</option></select>
              <span class="spacer" />
              <button v-if="streaming" type="button" class="send-btn stop" aria-label="停止生成" @click="stop"><Icon name="stop" :size="14" /></button>
              <button v-else type="button" class="send-btn" :disabled="!input.trim()" aria-label="发送" @click="send"><Icon name="send" :size="14" /></button>
            </div>
          </div>
          <div class="composer-hint">{{ researchMode ? '深度研究模式：拆解子问题 → 多轮检索 → 证据评估 → 报告级回答' : 'Enter 发送 · Shift + Enter 换行 · 回答附带可核查来源' }}</div>
        </div>
      </div>
    </section>

    <aside class="evidence-pane">
      <div class="evidence-head">
        <div><h3>参考来源</h3><div class="evidence-sub">{{ activeSources.length ? `${activeSources.length} 个知识片段` : (activeMsg ? '本轮未命中可引用来源' : '等待检索结果') }}</div></div>
        <button class="icon-btn" aria-label="收起参考来源" title="收起参考来源" @click="showEvidence = false"><Icon name="x" :size="15" /></button>
      </div>
      <div class="evidence-scroll">
        <template v-if="activeSources.length">
          <div v-for="s in activeSources" :id="'source-' + s.n" :key="s.chunkId + s.n" class="source-card"
               :class="{ active: activeSource === s.n }" @click="activeSource = activeSource === s.n ? null : s.n">
            <div class="source-top">
              <span class="source-n">{{ s.n }}</span>
              <div style="min-width:0;flex:1">
                <div class="source-name">{{ s.docName }}</div>
                <div class="source-meta">
                  <span class="badge" :class="sourceBadge(s).cls" style="font-size:9.5px;padding:1px 5px">{{ sourceBadge(s).label }}</span>
                  <span v-if="hasCitedMeta" class="badge" :class="isCited(s) ? 'green' : 'gray'" style="font-size:9.5px;padding:1px 5px">{{ isCited(s) ? '已引用' : '未引用' }}</span>
                  <span v-if="s.kbName">· {{ s.kbName }}</span>
                  <span v-if="s.page">· p.{{ s.page }}</span>
                  <span v-if="s.section">· {{ s.section }}</span>
                </div>
              </div>
            </div>
            <div class="source-snippet" :class="{ expanded: activeSource === s.n }" v-html="renderSnippet(s.snippet, activeMsg?.meta?.highlightTerms || [], activeSource === s.n ? 12 : 3, activeSource === s.n ? 2200 : 420)" />
            <div v-if="debug" class="source-scores">
              <div class="source-score">向量<b>{{ s.scores?.vector?.toFixed(3) }}</b></div>
              <div class="source-score">BM25<b>{{ s.scores?.bm25?.toFixed(1) }}</b></div>
              <div class="source-score">融合<b>{{ ((s.scores?.finalNorm || 0) * 100).toFixed(0) }}</b></div>
            </div>
            <div class="source-actions">
              <span style="font-size:10px;color:var(--muted-2)">点击片段可展开</span>
              <button v-if="s.sourceUrl" class="btn xs" @click.stop="openPreview(s)">打开原文档 <Icon name="external" :size="11" /></button>
              <button v-else class="btn xs" @click.stop="openPreview(s)">预览原文 <Icon name="external" :size="11" /></button>
            </div>
          </div>
        </template>
        <div v-else class="evidence-empty">
          <div class="orb"><Icon name="link" :size="24" /></div>
          <template v-if="activeMsg">本轮没有命中可引用的来源<br /><span style="font-size:11px">可尝试切换知识库或换个问法</span></template>
          <template v-else>回答问题后，这里会展示<br />命中的来源、章节和原文</template>
        </div>
      </div>
    </aside>

    <Teleport to="body">
      <div v-if="citePopover" class="cite-popover" :style="citePopover.style" @mouseenter="keepCitePopover" @mouseleave="onCiteLeave" @click="clickCitePopover">
        <div class="cite-popover-head">
          <span class="source-n">{{ citePopover.source.n }}</span>
          <div style="min-width:0;flex:1">
            <div class="cite-popover-title">{{ citePopover.source.docName }}</div>
            <div class="cite-popover-meta">
              <span class="badge" :class="sourceBadge(citePopover.source).cls" style="font-size:9.5px;padding:1px 5px">{{ sourceBadge(citePopover.source).label }}</span>
              <span v-if="citePopover.source.page">p.{{ citePopover.source.page }}</span>
              <span v-if="citePopover.source.section">· {{ citePopover.source.section }}</span>
            </div>
          </div>
        </div>
        <div class="cite-popover-snippet" v-html="renderSnippet(citePopover.source.snippet, citePopover.terms, 3, 240)" />
        <div class="cite-popover-foot">点击在右侧面板定位完整片段 →</div>
      </div>
    </Teleport>

    <Modal v-if="renaming" title="重命名会话" width="440px" @close="renaming = null">
      <div class="field"><label>会话名称</label><input v-model="renameTitle" class="input" maxlength="60" @keyup.enter="renameSession" /></div>
      <template #footer>
        <button class="btn" @click="renaming = null">取消</button>
        <button class="btn primary" @click="renameSession">保存</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除会话" width="420px" @close="deleting = null">
      <template #desc><p>将删除《{{ deleting.title }}》及其全部消息记录，不可恢复。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" @click="removeSession">确认删除</button>
      </template>
    </Modal>

    <Modal v-if="previewOpen" :title="`原文预览 · ${previewData?.name || '加载中'}`" width="860px" @close="previewOpen = false">
      <div v-if="previewLoading" class="skeleton" style="height:420px;border-radius:14px" />
      <template v-else-if="previewData">
        <div v-if="previewData.previewType === 'online'" class="form-hint">
          该文档来自在线平台，<a :href="previewData.sourceUrl" target="_blank" rel="noreferrer">点击打开原文档 ↗</a>
        </div>
        <iframe v-else-if="previewData.previewType === 'pdf'" class="doc-preview-frame" :src="`${previewData.fileUrl}#page=${previewData.page || 1}`" />
        <img v-else-if="previewData.previewType === 'image'" class="doc-preview-image" :src="previewData.fileUrl" :alt="previewData.name" />
        <pre v-else ref="previewBodyEl" class="doc-preview-text" v-html="previewHtml" />
      </template>
      <template #footer><button class="btn primary" @click="previewOpen = false">关闭</button></template>
    </Modal>
  </div>
</template>

<style scoped>
.desktop-sidebar-btn { display: grid; }
@media (max-width: 860px) { .desktop-sidebar-btn { display: none; } }
</style>
