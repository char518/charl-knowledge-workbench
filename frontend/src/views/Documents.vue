<script setup>
import { useRoute, useRouter } from 'vue-router'
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import Icon from '../components/Icon.vue'
import PageHeader from '../components/PageHeader.vue'
import Modal from '../components/Modal.vue'
import { api, API_BASE } from '../lib/api.js'
import { fmtBytes, fmtTime, fileBadge } from '../lib/format.js'
import { refreshStats, toast } from '../store.js'
const route = useRoute()
const router = useRouter()


const docs = ref([])
const kbs = ref([])
const kbFilter = ref('')
const statusFilter = ref(typeof route.query.status === 'string' ? route.query.status : '')
const loading = ref(true)
const query = ref('')
const reindexing = ref(null)
const editing = ref(null)
const editName = ref('')
const editKb = ref('')
const editTags = ref('')
const deleting = ref(null)
const busy = ref(false)
const strategy = ref('auto')
const selectedIds = ref([])
const batchModal = ref(null) // 'move' | 'tags' | 'delete'
const batchKb = ref('')
const batchTags = ref('')

const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
// 服务端已按 q/kb/status 过滤与分页，这里仅保留模板引用别名
const filtered = computed(() => docs.value)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const allSelected = computed(() => docs.value.length > 0 && docs.value.every(d => selectedIds.value.includes(d.id)))
function toggleAll(checked) {
  if (checked) selectedIds.value = [...new Set([...selectedIds.value, ...docs.value.map(d => d.id)])]
  else selectedIds.value = selectedIds.value.filter(id => !docs.value.some(d => d.id === id))
}
function toggleOne(id, checked) {
  if (checked) { if (!selectedIds.value.includes(id)) selectedIds.value.push(id) }
  else selectedIds.value = selectedIds.value.filter(x => x !== id)
}
function openBatch(action) {
  batchKb.value = kbs.value[0]?.id || 'kb_default'
  batchTags.value = ''
  batchModal.value = action
}
async function runBatch() {
  if (!selectedIds.value.length || !batchModal.value || busy.value) return
  busy.value = true
  try {
    const payload = { ids: selectedIds.value, action: batchModal.value }
    if (batchModal.value === 'move') payload.kb_id = batchKb.value
    if (batchModal.value === 'add_tags') {
      payload.tags = batchTags.value.split(/[,，]/).map(t => t.trim()).filter(Boolean)
      if (!payload.tags.length) { toast('请填写至少一个标签', 'error'); busy.value = false; return }
    }
    const res = await api.batchDocuments(payload)
    const msg = batchModal.value === 'delete' ? `已删除 ${res.affected} 份文档` : batchModal.value === 'move' ? `已移动 ${res.affected} 份文档` : `已为 ${res.affected} 份文档追加标签`
    toast(msg, 'success')
    selectedIds.value = []
    batchModal.value = null
    await load()
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
const totals = computed(() => ({
  chunks: docs.value.reduce((a, d) => a + (d.chunk_count || 0), 0),
  size: docs.value.reduce((a, d) => a + (d.size || 0), 0)
}))

let hasLoaded = false
let searchTimer = null
onMounted(async () => { await load(); hasLoaded = true; try { kbs.value = (await api.kbs()).knowledgeBases || [] } catch {} })
onActivated(() => { if (hasLoaded) load() })
async function load() {
  loading.value = true
  try {
    const params = { q: query.value.trim(), kb_id: kbFilter.value, page: page.value, pageSize: pageSize.value }
    if (statusFilter.value) params.status = statusFilter.value
    const data = await api.documents(params)
    docs.value = data.documents || []
    total.value = data.total || 0
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
watch([kbFilter, statusFilter], () => { page.value = 1; selectedIds.value = []; load() })
watch(query, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { page.value = 1; selectedIds.value = []; load() }, 300)
})
watch(page, () => load())
async function doReindex() {
  if (!reindexing.value) return
  busy.value = true
  try {
    const doc = (await api.reindex(reindexing.value.id, strategy.value)).document
    const i = docs.value.findIndex(d => d.id === doc.id)
    if (i >= 0) docs.value[i] = doc
    toast(`《${doc.name}》索引已重建，共 ${doc.chunk_count} 个 Chunk`, 'success')
    reindexing.value = null
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function doDelete() {
  if (!deleting.value) return
  busy.value = true
  try {
    const name = deleting.value.name
    await api.removeDocument(deleting.value.id)
    selectedIds.value = selectedIds.value.filter(id => id !== deleting.value.id)
    total.value = Math.max(0, total.value - 1)
    if (docs.value.length <= 1 && page.value > 1) page.value--
    else await load()
    toast(`已删除《${name}》及其 Chunk / 向量`, 'success')
    deleting.value = null
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
function openEdit(d) {
  editing.value = d
  editName.value = d.name
  editKb.value = d.kb_id || 'kb_default'
  editTags.value = (d.tags || []).join('，')
}
async function doEdit() {
  if (!editing.value || busy.value) return
  busy.value = true
  try {
    const payload = {}
    if (editName.value.trim() && editName.value.trim() !== editing.value.name) payload.name = editName.value.trim()
    if (editKb.value && editKb.value !== (editing.value.kb_id || 'kb_default')) payload.kb_id = editKb.value
    const tags = editTags.value.split(/[,，]/).map(t => t.trim()).filter(Boolean)
    if (JSON.stringify(tags) !== JSON.stringify(editing.value.tags || [])) payload.tags = tags
    if (!Object.keys(payload).length) { editing.value = null; return }
    const doc = (await api.updateDocument(editing.value.id, payload)).document
    const i = docs.value.findIndex(x => x.id === doc.id)
    if (i >= 0) docs.value[i] = doc
    toast(payload.kb_id ? '文档已移动到新知识库' : '文档已更新', 'success')
    editing.value = null
    refreshStats(true)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
function sourceLabel(t) {
  return { yuque: '语雀', feishu: '飞书', tencent_docs: '腾讯文档', paste: '文本入库', upload: '' }[t] || t || ''
}
function openFile(d) {
  if (d.source_url && ['yuque', 'feishu', 'tencent_docs'].includes(d.source_type)) window.open(d.source_url, '_blank', 'noopener')
  else window.open(API_BASE + '/api/documents/' + d.id + '/file', '_blank')
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="KNOWLEDGE ASSETS" title="文档管理">
      <template #desc><p>支持文件上传、纯文本与在线链接导入、标签分类、跨库移动及索引重建。</p></template>
      <template #actions>
        <button class="btn" :disabled="loading" @click="load"><span v-if="loading" class="spin" /><Icon v-else name="refresh" :size="15" />{{ loading ? '刷新中…' : '刷新列表' }}</button>
        <button class="btn primary" @click="router.push('/admin/upload')"><Icon name="upload" :size="15" />上传文件</button>
      </template>
    </PageHeader>

    <section class="table-card card">
      <div class="table-toolbar">
        <div style="display:flex;align-items:center;gap:12px;flex:1;flex-wrap:wrap">
          <h2>知识文档列表</h2>
          <span class="count-pill">{{ total }} 份文档 · 本页 {{ totals.chunks }} chunks</span>
        </div>
        <select v-model="statusFilter" class="mini-select" style="min-width:120px;height:38px">
          <option value="">全部状态</option>
          <option value="ready">已就绪</option>
          <option value="processing">处理中</option>
          <option value="failed">解析失败</option>
        </select>
        <select v-model="kbFilter" class="mini-select" style="min-width:150px;height:38px">
          <option value="">全部知识库</option>
          <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option>
        </select>
        <div class="search-box" style="width:240px">
          <Icon name="search" :size="15" />
          <input v-model="query" class="input" placeholder="搜索文件名或知识库" style="height:38px" />
          <button v-if="query" class="search-clear" aria-label="清空搜索" @click="query = ''"><Icon name="x" :size="13" /></button>
        </div>
      </div>
      <div v-if="selectedIds.length" class="batch-bar">
        <b>已选择 {{ selectedIds.length }} 份文档</b>
        <span class="spacer" />
        <button class="btn xs" @click="openBatch('add_tags')">批量打标签</button>
        <button class="btn xs" @click="openBatch('move')">批量移动</button>
        <button class="btn xs danger" @click="openBatch('delete')">批量删除</button>
        <button class="btn xs ghost" @click="selectedIds = []">取消</button>
      </div>
      <div class="table-wrap">
        <table class="data-table doc-table">
          <thead>
            <tr>
              <th style="width:36px;padding-right:0"><input type="checkbox" class="doc-check" :checked="allSelected" aria-label="全选本页" @change="toggleAll($event.target.checked)" /></th>
              <th class="doc-file-cell">文件名</th><th>知识库</th><th>类型</th><th>解析</th>
              <th style="text-align:right">Chunks</th><th style="text-align:right">大小</th><th>更新时间</th><th style="text-align:right">操作</th>
            </tr>
          </thead>
          <tbody v-if="!loading">
            <tr v-for="d in docs" :key="d.id">
              <td style="padding-right:0"><input type="checkbox" class="doc-check" :checked="selectedIds.includes(d.id)" :aria-label="`选择 ${d.name}`" @change="toggleOne(d.id, $event.target.checked)" /></td>
              <td class="doc-file-cell">
                <div class="td-file">
                  <div class="file-ico" :class="d.ext">{{ fileBadge(d.ext).label }}</div>
                  <div style="min-width:0;flex:1">
                    <div class="name" style="cursor:pointer" @click="router.push('/admin/chunks/' + d.id)">{{ d.name }}</div>
                    <div v-if="(d.tags || []).length" style="display:flex;gap:4px;flex-wrap:wrap;margin-top:3px"><span v-for="t in d.tags" :key="t" class="badge outline" style="font-size:9px;padding:1px 5px">{{ t }}</span></div>
                    <div class="sub"><span v-if="sourceLabel(d.source_type)">{{ sourceLabel(d.source_type) }} · </span>{{ d.page_count ? d.page_count + ' 页' : '无页码' }} · {{ (d.char_count || 0).toLocaleString() }} 字符</div>
                  </div>
                </div>
              </td>
              <td><span class="badge outline">{{ d.kb }}</span></td>
              <td><span class="badge gray">{{ d.ext.toUpperCase() }}</span></td>
              <td>
                <span class="badge" :class="d.parse_mode === 'ocr' ? 'amber' : d.status === 'failed' ? 'red' : 'green'">
                  {{ d.status === 'failed' ? '失败' : d.parse_mode === 'ocr' ? 'OCR' : '原生' }}
                </span>
                <span v-if="d.stale" class="badge amber" title="最近一次重建失败，当前索引为旧版本">索引过期</span>
              </td>
              <td style="text-align:right;font-weight:650">{{ d.chunk_count }}</td>
              <td style="text-align:right;color:var(--muted);white-space:nowrap">{{ fmtBytes(d.size) }}</td>
              <td style="color:var(--muted);white-space:nowrap">{{ fmtTime(d.updated_at) }}</td>
              <td>
                <div class="td-actions">
                  <button class="icon-btn" title="查看原文件" aria-label="查看原文件" @click="openFile(d)"><Icon name="external" :size="14" /></button>
                  <button class="icon-btn" title="查看切分" aria-label="查看切分" @click="router.push('/admin/chunks/' + d.id)"><Icon name="layers" :size="14" /></button>
                  <button class="icon-btn" title="检索测试" aria-label="检索测试" @click="router.push('/admin/retrieval/' + d.id)"><Icon name="search" :size="14" /></button>
                  <button class="icon-btn" title="重命名 / 移动 / 标签" aria-label="编辑文档" @click="openEdit(d)"><Icon name="edit" :size="14" /></button>
                  <button class="icon-btn" title="重建索引" aria-label="重建索引" @click="reindexing = d; strategy = d.strategy || 'auto'"><Icon name="refresh" :size="14" /></button>
                  <button class="icon-btn danger" title="删除文档" aria-label="删除文档" @click="deleting = d"><Icon name="trash" :size="14" /></button>
                </div>
              </td>
            </tr>
            <tr v-if="!filtered.length"><td colspan="9"><div class="empty-row">没有匹配的文档</div></td></tr>
          </tbody>
          <tbody v-else>
            <tr v-for="i in 4" :key="i"><td colspan="9"><div class="skeleton" style="height:38px" /></td></tr>
          </tbody>
        </table>
      </div>
      <div class="doc-cards">
        <template v-if="!loading">
          <div v-for="d in filtered" :key="d.id" class="doc-card">
            <div class="doc-card-head">
              <div class="file-ico" :class="d.ext">{{ fileBadge(d.ext).label }}</div>
              <div class="doc-card-main">
                <div class="doc-card-name" @click="router.push('/admin/chunks/' + d.id)">{{ d.name }}</div>
                <div v-if="(d.tags || []).length" style="display:flex;gap:4px;flex-wrap:wrap;margin-top:3px"><span v-for="t in d.tags" :key="t" class="badge outline" style="font-size:9px;padding:1px 5px">{{ t }}</span></div>
                <div class="doc-card-sub"><span v-if="sourceLabel(d.source_type)">{{ sourceLabel(d.source_type) }} · </span>{{ d.chunk_count }} chunks · {{ fmtBytes(d.size) }}</div>
              </div>
              <span class="badge" :class="d.status === 'failed' ? 'red' : d.parse_mode === 'ocr' ? 'amber' : 'green'">{{ d.status === 'failed' ? '失败' : d.parse_mode === 'ocr' ? 'OCR' : '原生' }}</span>
              <button class="icon-btn" title="查看原文件" aria-label="查看原文件" @click="openFile(d)"><Icon name="external" :size="14" /></button>
            </div>
            <div class="doc-card-meta"><span>{{ d.page_count ? d.page_count + ' 页' : '无页码' }}</span><span>{{ (d.char_count || 0).toLocaleString() }} 字符</span><span>{{ fmtTime(d.updated_at) }}</span></div>
            <div class="doc-card-actions">
              <button class="btn xs" @click="router.push('/admin/chunks/' + d.id)">查看切分</button>
              <button class="btn xs" @click="router.push('/admin/retrieval/' + d.id)">检索测试</button>
              <button class="btn xs" @click="openEdit(d)">重命名/移动</button>
              <button class="btn xs" @click="reindexing = d; strategy = d.strategy || 'auto'">重建索引</button>
              <button class="btn xs danger" @click="deleting = d">删除</button>
            </div>
          </div>
          <div v-if="!filtered.length" class="empty-soft">没有匹配的文档</div>
        </template>
        <template v-else>
          <div v-for="i in 3" :key="i" class="skeleton" style="height:118px;margin-bottom:10px;border-radius:16px" />
        </template>
      </div>
      <div v-if="!loading && total > 0" class="pagination-bar">
        <span class="pagination-info">共 {{ total }} 份文档 · 第 {{ page }} / {{ pageCount }} 页（每页 {{ pageSize }} 条）</span>
        <div class="pagination-actions">
          <button class="btn xs" :disabled="page <= 1" @click="page--"><Icon name="chevron-left" :size="13" />上一页</button>
          <button class="btn xs" :disabled="page >= pageCount" @click="page++">下一页<Icon name="chevron-right" :size="13" /></button>
        </div>
      </div>
    </section>

    <Modal v-if="editing" title="编辑文档" width="520px" @close="!busy && (editing = null)">
      <template #desc><p>移动知识库会同步更新全文索引与向量索引归属；重命名不允许修改扩展名。标签可用于检索精确过滤。</p></template>
      <div class="field"><label>文件名</label><input v-model="editName" class="input" /></div>
      <div class="field"><label>标签（逗号分隔，≤20 个）</label><input v-model="editTags" class="input" placeholder="财务，2026，制度" /></div>
      <div class="field"><label>所属知识库</label>
        <select v-model="editKb" class="select">
          <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option>
        </select>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="doEdit"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="reindexing" title="重建文档索引" width="520px" @close="!busy && (reindexing = null)">
      <template #desc><p>将重新解析《{{ reindexing.name }}》并按所选策略重新切分、写入向量索引。原 Chunk 会被替换。</p></template>
      <div class="field">
        <label>切分策略</label>
        <select v-model="strategy" class="select">
          <option value="auto">自动判断（推荐）</option><option value="structure">按章节结构</option>
          <option value="semantic">语义聚合</option><option value="sliding">固定窗口</option><option value="table">表格优先</option>
          <option value="qa">QA 问答对</option><option value="parent_child">父子分段</option>
        </select>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="reindexing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="doReindex"><span v-if="busy" class="spin" />确认重建</button>
      </template>
    </Modal>

    <Modal v-if="batchModal === 'move'" :title="`批量移动 ${selectedIds.length} 份文档`" width="460px" @close="!busy && (batchModal = null)">
      <template #desc><p>移动后将同步更新这些文档的全文索引与向量归属。</p></template>
      <div class="field"><label>目标知识库</label>
        <select v-model="batchKb" class="select">
          <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option>
        </select>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="batchModal = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="runBatch"><span v-if="busy" class="spin" />确认移动</button>
      </template>
    </Modal>

    <Modal v-if="batchModal === 'add_tags'" :title="`批量追加标签（${selectedIds.length} 份文档）`" width="460px" @close="!busy && (batchModal = null)">
      <template #desc><p>新标签将合并到现有标签中（自动去重，单篇上限 20 个）。</p></template>
      <div class="field"><label>标签（逗号分隔）</label><input v-model="batchTags" class="input" placeholder="财务，2026，制度" /></div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="batchModal = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="runBatch"><span v-if="busy" class="spin" />确认添加</button>
      </template>
    </Modal>

    <Modal v-if="batchModal === 'delete'" :title="`批量删除 ${selectedIds.length} 份文档`" width="460px" @close="!busy && (batchModal = null)">
      <template #desc><p>将物理删除所选文档的源文件、全部 Chunk 与向量索引，该操作不可恢复。</p></template>
      <template #footer>
        <button class="btn" :disabled="busy" @click="batchModal = null">取消</button>
        <button class="btn danger" :disabled="busy" @click="runBatch"><span v-if="busy" class="spin" />确认删除</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除文档" width="500px" @close="!busy && (deleting = null)">
      <template #desc><p>将物理删除《{{ deleting.name }}》的源文件、全部 Chunk 与向量索引，该操作不可恢复。</p></template>
      <div style="background:var(--red-soft);border:1px solid var(--red-border);border-radius:12px;padding:12px 14px;font-size:12px;color:var(--red-ink)">
        已存在的会话引用不会被删除，但后续检索将无法再命中该文档。
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="deleting = null">取消</button>
        <button class="btn danger" :disabled="busy" @click="doDelete"><span v-if="busy" class="spin" />确认删除</button>
      </template>
    </Modal>
  </div>
</template>
