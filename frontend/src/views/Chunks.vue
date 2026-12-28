<script setup>
import { useRoute, useRouter } from 'vue-router'
import { computed, nextTick, onActivated, onMounted, ref, watch } from 'vue'
import Icon from '../components/Icon.vue'
import PageHeader from '../components/PageHeader.vue'
import Modal from '../components/Modal.vue'
import { api } from '../lib/api.js'
import { fmtTime, renderChunkContent } from '../lib/format.js'
import { store, refreshStats, toast } from '../store.js'
const router = useRouter()


const docs = ref([])
const chunks = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const route = useRoute()
const docFilter = ref(route.params.docId || '')
const search = ref('')
const typeFilter = ref('all')
const loading = ref(true)
const selected = ref(null)
const editing = ref(false)
const editContent = ref('')
const saving = ref(false)
const deleting = ref(false)
const mobileDetail = ref(false)
const viewMode = ref('list')
const bchunks = ref([])
const bdoc = ref(null)
const bLoading = ref(false)
const splitTarget = ref(null)
const splitAt = ref(null)
const mergePair = ref(null)
const movePair = ref(null)
const moveChars = ref(20)
const moveDir = ref(1)
const intervening = ref(false)
const discardOpen = ref(false)
const pendingSelect = ref(null)
let timer

const hasMore = computed(() => chunks.value.length < total.value)
const dirty = computed(() => editing.value && selected.value && editContent.value !== selected.value.content)
const locked = computed(() => editing.value && dirty.value)
const contentHtml = computed(() => selected.value ? renderChunkContent(selected.value.content) : '')
const visibleKeywords = computed(() => (selected.value?.keywords || []).filter(k => k.length > 1 && !/^[\d\s.,%]+$/.test(k) && !/^[a-z]{1,2}$/i.test(k)).slice(0, 8))
const selectedDoc = computed(() => docs.value.find(d => d.id === docFilter.value))

let hasLoaded = false
onMounted(async () => {
  try { docs.value = (await api.documents({ page: 1, pageSize: 200 })).documents } catch {}
  await load()
  hasLoaded = true
})
onActivated(async () => {
  if (!hasLoaded || locked.value) return
  try { docs.value = (await api.documents({ page: 1, pageSize: 200 })).documents } catch {}
  await load(true)
})
watch(() => route.params.docId, id => {
  const next = id || ''
  if (next !== docFilter.value) docFilter.value = next
})
let revertingFilter = false
watch(docFilter, (val, old) => {
  if (revertingFilter) { revertingFilter = false; return }
  if (editing.value && dirty.value) {
    pendingSelect.value = { type: 'doc', val }
    discardOpen.value = true
    revertingFilter = true
    docFilter.value = old
    return
  }
  editing.value = false; mobileDetail.value = false
  page.value = 1; load(true)
  if (viewMode.value === 'boundary') loadBoundary()
})
watch(typeFilter, (val, old) => {
  if (revertingFilter) { revertingFilter = false; return }
  if (editing.value && dirty.value) {
    pendingSelect.value = { type: 'filter', val }
    discardOpen.value = true
    revertingFilter = true
    typeFilter.value = old
    return
  }
  editing.value = false; mobileDetail.value = false
  page.value = 1; load(true)
})
function onSearch() {
  if (locked.value) return
  clearTimeout(timer)
  timer = setTimeout(() => { page.value = 1; load(true) }, 300)
}
function refresh() {
  if (locked.value) return toast('请先保存或取消当前 Chunk 的修改', 'info')
  load(true)
}
function canIntervene(c) { return ['text', 'code'].includes(c.chunk_type) }
async function loadBoundary() {
  if (!docFilter.value) { bchunks.value = []; bdoc.value = null; return }
  bLoading.value = true
  try {
    const data = await api.boundaryView(docFilter.value)
    bchunks.value = data.chunks || []
    bdoc.value = data.document
  } catch (e) { toast(e.message, 'error') }
  finally { bLoading.value = false }
}
watch(viewMode, m => { if (m === 'boundary') loadBoundary() })
const splitSentences = computed(() => {
  if (!splitTarget.value) return []
  const content = splitTarget.value.content || ''
  const out = []
  let offset = 0
  for (const m of content.matchAll(/[^。！？；\n]+[。！？；\n]?/g)) {
    offset += m[0].length
    out.push({ text: m[0], end: offset })
  }
  return out
})
function openSplit(c) { splitTarget.value = c; splitAt.value = null }
async function afterIntervene(msg) {
  toast(msg, 'success')
  await Promise.all([loadBoundary(), load(true)])
  refreshStats(true)
}
async function doSplit() {
  if (!splitTarget.value || !splitAt.value) return
  intervening.value = true
  try {
    await api.splitChunk(splitTarget.value.id, splitAt.value)
    splitTarget.value = null
    await afterIntervene('已按句末边界拆分，向量与索引已重建')
  } catch (e) { toast(e.message, 'error') }
  finally { intervening.value = false }
}
function openMerge(a, b) { mergePair.value = [a, b] }
async function doMerge() {
  if (!mergePair.value) return
  intervening.value = true
  try {
    await api.mergeChunks(mergePair.value.map(c => c.id))
    mergePair.value = null
    await afterIntervene('相邻两块已合并，索引已重建')
  } catch (e) { toast(e.message, 'error') }
  finally { intervening.value = false }
}
function openMove(a, b) { movePair.value = [a, b]; moveChars.value = 20; moveDir.value = 1 }
async function doMove() {
  if (!movePair.value || !moveChars.value) return
  intervening.value = true
  try {
    await api.moveBoundary({ leftId: movePair.value[0].id, rightId: movePair.value[1].id, moveChars: moveDir.value * Math.abs(moveChars.value) })
    movePair.value = null
    await afterIntervene('边界已移动，两块向量与索引已重建')
  } catch (e) { toast(e.message, 'error') }
  finally { intervening.value = false }
}
function chunkBadge(c) {
  if (c.chunk_type === 'table') return { label: 'TABLE', cls: 'amber', tip: '表格保护块' }
  if (c.chunk_type === 'qa') return { label: 'QA', cls: 'violet', tip: '问答对：按问题向量化，答案为证据' }
  if (c.chunk_type === 'parent') return { label: '父块', cls: 'gray', tip: '父块只作上下文，不参与检索' }
  if (c.parent_id) return { label: '子块', cls: 'blue', tip: '子块参与检索，命中后返回父块上下文' }
  if (c.protected) return { label: 'PROTECTED', cls: 'violet', tip: '保护块' }
  return { label: 'TEXT', cls: 'blue', tip: '文本块' }
}

async function load(reset = false) {
  loading.value = reset || !chunks.value.length
  if (reset) { page.value = 1; chunks.value = [] }
  const params = { page: page.value, pageSize }
  if (docFilter.value) params.doc = docFilter.value
  if (search.value.trim()) params.q = search.value.trim()
  if (typeFilter.value === 'table') params.type = 'table'
  try {
    const data = await api.chunks(params)
    total.value = data.total
    if (page.value === 1) chunks.value = data.chunks
    else {
      const merged = [...chunks.value, ...data.chunks]
      chunks.value = [...new Map(merged.map(c => [c.id, c])).values()]
    }
    const focusId = sessionStorage.getItem('focusChunk')
    if (focusId) {
      let focus = chunks.value.find(c => c.id === focusId)
      if (!focus && page.value === 1) {
        try {
          const res = await api.chunk(focusId)
          if (res.chunk && (!docFilter.value || res.chunk.doc_id === docFilter.value)) {
            focus = res.chunk
            chunks.value.unshift(focus)
          }
        } catch {}
      }
      if (focus) { applySelect(focus, true); sessionStorage.removeItem('focusChunk'); return }
    }
    if (!selected.value || !chunks.value.some(c => c.id === selected.value.id)) applySelect(chunks.value[0] || null)
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
async function loadMore() { page.value++; await load(false) }
function chunkPreview(s) {
  return String(s || '').replace(/<[^>]+>/g, ' ').replace(/\|/g, ' ').replace(/\s+/g, ' ').trim()
}
function applySelect(c, openSheet = false) {
  selected.value = c
  editing.value = false
  editContent.value = c?.content || ''
  if (openSheet && window.innerWidth <= 860) mobileDetail.value = true
}
function select(c, openSheet = false) {
  if (editing.value && dirty.value && c?.id !== selected.value?.id) {
    pendingSelect.value = { c, openSheet }
    discardOpen.value = true
    return
  }
  if (c?.id === selected.value?.id) {
    if (openSheet && window.innerWidth <= 860) mobileDetail.value = true
    return
  }
  applySelect(c, openSheet)
}
function confirmDiscard() {
  const target = pendingSelect.value
  discardOpen.value = false
  pendingSelect.value = null
  if (!target) return
  if (target.type === 'doc') {
    editing.value = false
    docFilter.value = target.val
  } else if (target.type === 'filter') {
    editing.value = false
    typeFilter.value = target.val
  } else {
    applySelect(target.c, target.openSheet)
  }
}
async function save() {
  if (!selected.value || saving.value) return
  saving.value = true
  try {
    const { chunk } = await api.updateChunk(selected.value.id, { content: editContent.value, enabled: selected.value.enabled })
    const i = chunks.value.findIndex(c => c.id === chunk.id)
    if (i >= 0) chunks.value[i] = chunk
    selected.value = chunk
    editing.value = false
    toast('Chunk 已保存，向量已重新计算', 'success')
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
  finally { saving.value = false }
}
async function toggleEnabled() {
  if (!selected.value) return
  try {
    const next = !selected.value.enabled
    const { chunk } = await api.updateChunk(selected.value.id, { content: selected.value.content, enabled: next })
    const i = chunks.value.findIndex(c => c.id === chunk.id)
    if (i >= 0) chunks.value[i] = chunk
    selected.value = chunk
    toast(next ? '已启用该 Chunk 参与检索' : '已停用该 Chunk，不会出现在召回结果中', next ? 'success' : 'info')
  } catch (e) { toast(e.message, 'error') }
}
async function remove() {
  if (!selected.value) return
  try {
    await api.removeChunk(selected.value.id)
    chunks.value = chunks.value.filter(c => c.id !== selected.value.id)
    total.value--
    deleting.value = false
    mobileDetail.value = false
    toast('Chunk 已删除', 'success')
    select(chunks.value[0] || null)
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="CHUNK EXPLORER" title="切分结果观测与编辑">
      <template #actions>
        <button class="btn" :disabled="locked" @click="refresh"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn primary" @click="router.push('/admin/upload')"><Icon name="upload" :size="15" />导入文档</button>
      </template>
    </PageHeader>

    <section class="chunk-toolbar card">
      <div style="min-width:180px">
        <select v-model="docFilter" class="select" style="height:38px" :disabled="locked">
          <option value="">全部文档</option>
          <option v-for="d in docs" :key="d.id" :value="d.id">{{ d.name }}</option>
        </select>
      </div>
      <div class="search-box chunk-search">
        <Icon name="search" :size="15" />
        <input v-model="search" class="input" style="height:38px" placeholder="搜索 Chunk 内容或关键词" :disabled="locked" @input="onSearch" />
        <button v-if="search" class="search-clear" :disabled="locked" aria-label="清空搜索" @click="search = ''; onSearch()"><Icon name="x" :size="13" /></button>
      </div>
      <div class="seg">
        <button :disabled="locked" :class="{ active: typeFilter === 'all' }" @click="typeFilter = 'all'">全部</button>
        <button :disabled="locked" :class="{ active: typeFilter === 'table' }" @click="typeFilter = 'table'">表格块</button>
      </div>
      <div class="seg">
        <button :disabled="locked" :class="{ active: viewMode === 'list' }" @click="viewMode = 'list'">列表</button>
        <button :disabled="locked" :class="{ active: viewMode === 'boundary' }" title="按原文顺序查看切分边界，可拆分/合并/移动边界" @click="viewMode = 'boundary'">边界视图</button>
      </div>
      <span class="count-pill">{{ total }} chunks</span>
    </section>

    <section v-if="viewMode === 'boundary'" class="card section-card">
      <div v-if="!docFilter" class="empty-soft" style="margin:10px"><div class="big"><Icon name="layers" :size="26" /></div>请先在上方选择一个文档，查看它的切分边界</div>
      <div v-else-if="bLoading" style="padding:12px"><div v-for="i in 4" :key="i" class="skeleton" style="height:90px;margin-bottom:10px" /></div>
      <template v-else>
        <div class="bv-meta">{{ bdoc?.name }} · {{ bdoc?.strategyLabel || bdoc?.strategy }} · {{ bchunks.length }} 块（含停用/父块，按原文顺序）</div>
        <div class="bv-wrap">
          <template v-for="(c, i) in bchunks" :key="c.id">
            <div class="bv-seg" :class="{ off: !c.enabled, parent: c.chunk_type === 'parent' }">
              <div class="bv-head">
                <span class="chunk-idx">#{{ c.idx }}</span>
                <span class="badge" :class="chunkBadge(c).cls" :title="chunkBadge(c).tip">{{ chunkBadge(c).label }}</span>
                <span v-if="c.section_title" class="bv-section">{{ c.section_title }}</span>
                <span style="flex:1" />
                <span class="bv-tok">{{ c.tokens }} tok</span>
                <button class="btn xs" :disabled="!canIntervene(c) || intervening" :title="canIntervene(c) ? '按句末边界拆分为两块' : 'QA/父块/表格块不支持拆分'" @click="openSplit(c)"><Icon name="edit" :size="11" />拆分</button>
              </div>
              <div class="bv-content">{{ c.content }}</div>
            </div>
            <div v-if="i < bchunks.length - 1" class="bv-boundary">
              <span class="bv-line" />
              <div class="bv-actions">
                <button class="btn xs" :disabled="!canIntervene(c) || !canIntervene(bchunks[i + 1]) || intervening" title="合并这两个相邻块" @click="openMerge(c, bchunks[i + 1])"><Icon name="layers" :size="11" />合并</button>
                <button class="btn xs" :disabled="!canIntervene(c) || !canIntervene(bchunks[i + 1]) || intervening" title="在两块之间移动文本" @click="openMove(c, bchunks[i + 1])"><Icon name="arrow-right" :size="11" />移动边界</button>
              </div>
              <span class="bv-line" />
            </div>
          </template>
        </div>
        <div class="form-hint" style="margin-top:10px">拆分/合并/移动边界会立即重建相关块的向量与全文索引；QA 原子块、父块、表格保护块不支持拆合（可直接编辑内容）。</div>
      </template>
    </section>

    <section v-else class="chunk-layout">
      <div class="chunk-list-panel card">
        <div v-if="loading" style="padding:12px">
          <div v-for="i in 6" :key="i" class="skeleton" style="height:74px;margin-bottom:8px" />
        </div>
        <template v-else>
          <button v-for="c in chunks" :key="c.id" class="chunk-item" :class="{ selected: selected?.id === c.id }" @click="select(c, true)">
            <div class="chunk-item-top">
              <span class="chunk-idx">#{{ c.idx }}</span>
              <span class="badge" :class="chunkBadge(c).cls" :title="chunkBadge(c).tip">
                {{ chunkBadge(c).label }}
              </span>
              <span class="badge" :class="c.enabled ? 'green' : 'gray'">{{ c.enabled ? '启用' : '停用' }}</span>
              <span style="flex:1" />
              <span style="font-size:10.5px;color:var(--muted-2)">{{ c.tokens }} tok(估算)</span>
            </div>
            <div class="chunk-preview">{{ chunkPreview(c.content) }}</div>
            <div class="chunk-mini">
              <span>{{ c.doc_name }}</span><span>·</span><span>p.{{ c.page }}</span>
              <span v-if="c.section_title">·</span><span v-if="c.section_title">{{ c.section_title }}</span>
            </div>
          </button>
          <div v-if="!chunks.length" class="empty-soft" style="margin:10px"><div class="big"><Icon name="layers" :size="26" /></div>没有匹配的 Chunk</div>
          <button v-if="hasMore" class="btn" style="width:calc(100% - 20px);margin:8px 10px" @click="loadMore">加载更多（{{ chunks.length }} / {{ total }}）</button>
        </template>
      </div>

      <div class="chunk-detail card" :class="{ 'mobile-open': mobileDetail }">
        <template v-if="selected">
          <div class="detail-head">
            <div>
              <div class="eyebrow">DETAIL</div>
              <h2>Chunk 详情</h2>
            </div>
            <div class="detail-actions">
              <button class="icon-btn mobile-close" @click="mobileDetail = false"><Icon name="x" :size="16" /></button>
              <button v-if="!editing" class="btn sm" @click="editing = true; editContent = selected.content"><Icon name="edit" :size="14" />编辑</button>
              <button v-else class="btn sm" @click="editing = false">取消</button>
              <button v-if="!editing" class="btn sm danger" @click="deleting = true"><Icon name="trash" :size="14" />删除</button>
            </div>
          </div>

          <div style="display:flex;align-items:center;gap:10px;margin-top:16px;padding:11px 14px;background:var(--bg-2);border:1px solid var(--line);border-radius:12px">
            <span style="font-size:12px;font-weight:650">参与检索</span>
            <span style="font-size:11px;color:var(--muted)">停用后该块不会出现在召回结果中</span>
            <span style="flex:1" />
            <button class="switch" :class="{ on: selected.enabled }" :disabled="locked" :aria-pressed="selected.enabled" aria-label="切换是否参与检索" @click="toggleEnabled" />
          </div>

          <div class="meta-grid">
            <div class="meta-item"><div class="k">Chunk ID</div><div class="v">{{ selected.id }}</div></div>
            <div class="meta-item"><div class="k">Document</div><div class="v">{{ selected.doc_name }}</div></div>
            <div class="meta-item"><div class="k">Page</div><div class="v">p.{{ selected.page }}</div></div>
            <div class="meta-item"><div class="k">Tokens（估算）</div><div class="v">{{ selected.tokens }}</div></div>
            <div class="meta-item"><div class="k">Offsets</div><div class="v">{{ selected.start_offset }} → {{ selected.end_offset }}</div></div>
            <div class="meta-item"><div class="k">Vector ID</div><div class="v">{{ selected.vector_id || '—' }}</div></div>
            <div class="meta-item" style="grid-column:span 2"><div class="k">Section Path</div><div class="v">{{ selected.section_path || selected.section_title || '—' }}</div></div>
          </div>

          <div class="card-head" style="margin:20px 0 0">
            <div><div class="eyebrow">CONTENT</div><h2 style="font-size:16px">内容正文</h2></div>
            <span style="font-size:10.5px;color:var(--muted-2)">更新于 {{ fmtTime(selected.updated_at) }}</span>
          </div>
          <textarea v-if="editing" v-model="editContent" class="textarea editor" />
          <div v-else class="content-box rich-content" v-html="contentHtml" />
          <div v-if="editing" style="display:flex;gap:9px;margin-top:12px">
            <button class="btn primary" :disabled="saving || !dirty" @click="save"><span v-if="saving" class="spin" />保存并重算向量</button>
            <button class="btn" @click="editing = false">取消</button>
            <span class="form-hint" style="align-self:center">编辑后会自动更新 keywords / tokens / vector</span>
          </div>
          <div v-if="visibleKeywords.length" class="keyword-row">
            <span class="keyword-label">关键词</span>
            <span v-for="k in visibleKeywords" :key="k" class="term-chip">{{ k }}</span>
          </div>
        </template>
        <div v-else class="empty-soft" style="margin-top:40px"><div class="big"><Icon name="layers" :size="30" /></div>选择左侧一个 Chunk 查看详情</div>
      </div>
    </section>

    <div v-if="mobileDetail" class="sheet-backdrop" @click="mobileDetail = false" />

    <Modal v-if="discardOpen" title="放弃未保存的修改？" width="440px" @close="discardOpen = false; pendingSelect = null">
      <template #desc><p>当前 Chunk 的正文已被修改，切换后这些修改将丢失。</p></template>
      <template #footer>
        <button class="btn" @click="discardOpen = false; pendingSelect = null">继续编辑</button>
        <button class="btn danger" @click="confirmDiscard">放弃修改</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除 Chunk" width="480px" @close="deleting = false">
      <template #desc><p>将从向量索引与文档中移除该 Chunk，不可恢复。</p></template>
      <div style="background:var(--bg-2);border:1px solid var(--line);border-radius:12px;padding:12px;font-size:11.5px;color:var(--muted);max-height:120px;overflow:auto">
        {{ selected?.content.slice(0, 240) }}
      </div>
      <template #footer>
        <button class="btn" @click="deleting = false">取消</button>
        <button class="btn danger" @click="remove">确认删除</button>
      </template>
    </Modal>

    <Modal v-if="splitTarget" title="拆分 Chunk" width="680px" @close="!intervening && (splitTarget = null)">
      <template #desc><p>点击句子选择拆分点（在该句之后拆分）；两部分各需至少 8 字，拆分后立即重建向量与全文索引。</p></template>
      <div class="split-picker">
        <span v-for="(sen, i) in splitSentences" :key="i" class="split-sent" :class="{ active: splitAt === sen.end, before: splitAt != null && sen.end <= splitAt }" @click="splitAt = sen.end">{{ sen.text }}</span>
      </div>
      <div v-if="splitAt" class="form-hint" style="margin-top:8px">拆分点：第 {{ splitAt }} 字后 · 左 {{ splitAt }} 字 / 右 {{ (splitTarget.content || '').length - splitAt }} 字</div>
      <template #footer>
        <button class="btn" :disabled="intervening" @click="splitTarget = null">取消</button>
        <button class="btn primary" :disabled="!splitAt || intervening" @click="doSplit"><span v-if="intervening" class="spin" />确认拆分</button>
      </template>
    </Modal>

    <Modal v-if="mergePair" title="合并相邻 Chunk" width="620px" @close="!intervening && (mergePair = null)">
      <template #desc><p>将 #{{ mergePair[0].idx }} 与 #{{ mergePair[1].idx }} 合并为一块（内容按顺序拼接），删除后块并重建索引。</p></template>
      <div class="bv-content" style="max-height:260px;overflow:auto">{{ (mergePair[0].content + '\n\n' + mergePair[1].content).slice(0, 600) }}{{ (mergePair[0].content.length + mergePair[1].content.length) > 600 ? '…' : '' }}</div>
      <template #footer>
        <button class="btn" :disabled="intervening" @click="mergePair = null">取消</button>
        <button class="btn primary" :disabled="intervening" @click="doMerge"><span v-if="intervening" class="spin" />确认合并</button>
      </template>
    </Modal>

    <Modal v-if="movePair" title="移动切分边界" width="560px" @close="!intervening && (movePair = null)">
      <template #desc><p>在 #{{ movePair[0].idx }}（左）与 #{{ movePair[1].idx }}（右）之间移动文本；优先吸附到句末边界，移动后两块各需至少 8 字。</p></template>
      <div class="form-row">
        <div class="field"><label>方向</label>
          <select v-model.number="moveDir" class="select"><option :value="1">左块末尾 → 右块开头</option><option :value="-1">右块开头 → 左块末尾</option></select>
        </div>
        <div class="field"><label>移动字数</label><input v-model.number="moveChars" class="input" type="number" min="1" max="2000" /></div>
      </div>
      <div class="form-hint">左块当前 {{ movePair[0].content.length }} 字 · 右块当前 {{ movePair[1].content.length }} 字</div>
      <template #footer>
        <button class="btn" :disabled="intervening" @click="movePair = null">取消</button>
        <button class="btn primary" :disabled="intervening || !moveChars" @click="doMove"><span v-if="intervening" class="spin" />确认移动</button>
      </template>
    </Modal>
  </div>
</template>
