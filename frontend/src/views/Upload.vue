<script setup>
import { useRouter } from 'vue-router'
import { computed, onMounted, ref } from 'vue'
import Icon from '../components/Icon.vue'
import PageHeader from '../components/PageHeader.vue'
import { api, streamJobEvents } from '../lib/api.js'
import { fmtBytes, fmtTime, fileBadge } from '../lib/format.js'
import { refreshStats, toast } from '../store.js'
const router = useRouter()


const tab = ref('file')
const kbs = ref([])
const kbId = ref('')
const strategy = ref('auto')
const drag = ref(false)
const files = ref([])
const fileInput = ref(null)
const textTitle = ref('')
const textContent = ref('')
const url = ref('')
const uploading = ref(false)
const result = ref(null)
const batchSummary = ref([])
const dupNotice = ref([])
const recent = ref([])
const job = ref(null)
const STRATEGY_LABEL = {
  auto: '自动判断', structure: '按章节结构', semantic: '语义聚合',
  sliding: '固定窗口', table: '表格优先', qa: 'QA 问答对', parent_child: '父子分段'
}
const steps = ref([
  { key: 'save', title: '保存源文件', desc: '落盘原始文件并登记文档主数据', status: 'idle', ms: 0 },
  { key: 'parse', title: '解析与 OCR 路由', desc: '按类型、文本密度、表格与图片数选择解析链路', status: 'idle', ms: 0 },
  { key: 'section', title: '构建 Section 与切分', desc: '识别标题层级、保护表格结构并生成 Chunk', status: 'idle', ms: 0 },
  { key: 'chunk', title: '向量化', desc: '调用 Embedding 并写入 Milvus / 向量索引', status: 'idle', ms: 0 },
  { key: 'embed', title: '全文索引', desc: '写入 SQLite FTS5 关键词索引', status: 'idle', ms: 0 },
  { key: 'ready', title: '完成入库', desc: '文档进入可检索、可问答状态', status: 'idle', ms: 0 }
])
const thresholds = [10, 32, 45, 55, 80, 92]
const strategies = [
  { v: 'auto', l: '自动判断（推荐）' }, { v: 'structure', l: '按章节结构' },
  { v: 'semantic', l: '语义聚合' }, { v: 'sliding', l: '固定窗口' }, { v: 'table', l: '表格优先' },
  { v: 'qa', l: 'QA 问答对（问/答标记或问题/答案表格）' }, { v: 'parent_child', l: '父子分段（子块检索 · 父块上下文）' }
]
const canUpload = computed(() => {
  if (!kbId.value) return false
  if (tab.value === 'file') return files.value.length > 0
  if (tab.value === 'text') return textContent.value.trim().length >= 10
  return !!url.value.trim()
})
const selectedKb = computed(() => kbs.value.find(k => k.id === kbId.value))

onMounted(async () => {
  try {
    kbs.value = (await api.kbs()).knowledgeBases || []
    if (kbs.value.length && !kbId.value) kbId.value = kbs.value[0].id
  } catch (e) { toast(e.message, 'error') }
  await loadRecent()
})
async function loadRecent() {
  try { recent.value = (await api.documents()).documents.slice(0, 4) } catch {}
}
function openFilePicker() { fileInput.value?.click() }
function onPick(e) { const list = Array.from(e.target.files || []); if (list.length) addFiles(list); e.target.value = '' }
function onDrop(e) { drag.value = false; const list = Array.from(e.dataTransfer.files || []); if (list.length) addFiles(list) }
const allowedExts = ['pdf', 'docx', 'doc', 'md', 'markdown', 'txt', 'csv', 'tsv', 'html', 'htm', 'png', 'jpg', 'jpeg', 'webp', 'tiff', 'bmp', 'xlsx', 'xls', 'pptx']
function addFiles(list) {
  const next = [...files.value]
  let skipped = 0
  for (const f of list) {
    const ext = f.name.split('.').pop().toLowerCase()
    if (!allowedExts.includes(ext)) { toast(`暂不支持 .${ext} 文件（${f.name}）`, 'error'); continue }
    if (f.size > 30 * 1024 * 1024) { toast(`${f.name} 超过 30MB 限制`, 'error'); continue }
    if (next.length >= 10) { skipped++; continue }
    if (!next.some(x => x.name === f.name && x.size === f.size && x.lastModified === f.lastModified)) {
      next.push(f)
    }
  }
  if (skipped) toast(`单次最多上传 10 个文件，已忽略其余 ${skipped} 个`, 'info')
  files.value = next
  result.value = null
  batchSummary.value = []
}
function removeFile(idx) {
  files.value = files.value.filter((_, i) => i !== idx)
}
function resetSteps() { steps.value.forEach(s => { s.status = 'idle'; s.ms = 0 }) }
function applyJob(j) {
  job.value = j
  const p = j.progress || 0
  const failed = j.status === 'failed'
  steps.value.forEach((s, i) => {
    if (j.status === 'succeeded') s.status = 'done'
    else if (failed) s.status = i === Math.max(0, thresholds.findIndex(t => p < t) - 1) ? 'failed' : (p >= thresholds[i] ? 'done' : s.status)
    else if (p >= thresholds[i]) s.status = 'done'
    else if (i === 0 ? p < thresholds[0] : p >= thresholds[i - 1]) s.status = 'running'
    else s.status = 'idle'
  })
}
async function retryJob() {
  if (!job.value || uploading.value) return
  uploading.value = true
  try {
    const res = await api.retryJob(job.value.id)
    await waitJob(res.jobId)
    const det = await api.job(res.jobId)
    if (det.job.doc_id) result.value = (await api.document(det.job.doc_id)).document
    toast('任务已重试完成', 'success')
    refreshStats(true)
    await loadRecent()
  } catch (e) { toast(e.message, 'error') }
  finally { uploading.value = false }
}
async function waitJob(jid) {
  await streamJobEvents(jid, applyJob)
  const final = (await api.job(jid)).job
  applyJob(final)
  return final
}
async function startFileUpload() {
  if (!canUpload.value || uploading.value) return
  uploading.value = true; result.value = null; batchSummary.value = []; dupNotice.value = []; resetSteps()
  try {
    const res = await api.uploadFiles(files.value, kbId.value, strategy.value)
    if (res.duplicates?.length) {
      dupNotice.value = res.duplicates
      toast(`已跳过 ${res.duplicates.length} 个重复文件`, 'info')
    }
    const jids = res.jobIds || []
    if (!jids.length) {
      if (res.duplicates?.length) { await loadRecent(); return }
      throw new Error('未创建上传任务')
    }
    const outcomes = []
    let lastDoc = null
    for (let i = 0; i < jids.length; i++) {
      resetSteps()
      const final = await waitJob(jids[i])
      if (final.status === 'failed' || final.status === 'interrupted') {
        outcomes.push({ ok: false, name: final.detail || `任务 #${i + 1}`, error: final.error || '解析入库失败' })
      } else {
        const det = await api.document(final.doc_id)
        lastDoc = det.document
        outcomes.push({ ok: true, id: det.document.id, name: det.document.name, chunks: det.document.chunk_count })
      }
    }
    batchSummary.value = outcomes
    const okCount = outcomes.filter(o => o.ok).length
    const failCount = outcomes.length - okCount
    if (jids.length === 1 && lastDoc) {
      result.value = lastDoc
      toast(`已入库《${lastDoc.name}》，生成 ${lastDoc.chunk_count} 个 Chunk`, 'success', '入库完成')
    } else if (failCount === 0) {
      toast(`批量入库完成，共 ${okCount} 个文件`, 'success', '入库完成')
    } else {
      toast(`完成 ${okCount} 个，失败 ${failCount} 个`, failCount === outcomes.length ? 'error' : 'info', '批量入库结束')
    }
    files.value = []
    if (fileInput.value) fileInput.value.value = ''
    await Promise.all([loadRecent(), refreshStats(true)])
  } catch (e) {
    toast(e.message, 'error', '上传解析失败')
  } finally { uploading.value = false }
}
async function startTextIngest() {
  if (!canUpload.value || uploading.value) return
  uploading.value = true; result.value = null; resetSteps()
  try {
    const res = await api.ingestText({ title: textTitle.value || '未命名文本', content: textContent.value, kb_id: kbId.value, strategy: strategy.value })
    const doc = res.document
    const ms = Object.fromEntries((res.events || []).map(e => [e.stage, e.ms]))
    steps.value.forEach((s, i) => { s.status = 'done'; s.ms = Math.round([ms.save, ms.parse, 0, ms.embed, ms.chunk, ms.ready][i] || 0) })
    result.value = doc
    toast(`已入库《${doc.name}》，生成 ${doc.chunk_count} 个 Chunk`, 'success', '入库完成')
    textTitle.value = ''; textContent.value = ''
    await Promise.all([loadRecent(), refreshStats(true)])
  } catch (e) { toast(e.message, 'error', '文本入库失败') }
  finally { uploading.value = false }
}
async function startUrlImport() {
  if (!canUpload.value || uploading.value) return
  uploading.value = true; result.value = null; resetSteps()
  try {
    const res = await api.ingestUrl({ url: url.value.trim(), kb_id: kbId.value, strategy: strategy.value })
    const final = await waitJob(res.jobId)
    if (final.status === 'failed' || final.status === 'interrupted') throw new Error(final.error || '在线文档导入失败')
    const det = await api.document(final.doc_id)
    result.value = det.document
    toast(`已导入在线文档《${det.document.name}》`, 'success', '导入完成')
    url.value = ''
    await Promise.all([loadRecent(), refreshStats(true)])
  } catch (e) { toast(e.message, 'error', '在线导入失败') }
  finally { uploading.value = false }
}
function start() {
  if (tab.value === 'file') return startFileUpload()
  if (tab.value === 'text') return startTextIngest()
  return startUrlImport()
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="INGESTION" title="上传入库">
      <template #actions>
        <button class="btn" @click="router.push('/admin/documents')"><Icon name="files" :size="15" />查看文档列表</button>
        <button class="btn" @click="loadRecent"><Icon name="refresh" :size="15" />刷新数据</button>
      </template>
    </PageHeader>

    <section class="upload-grid">
      <div class="upload-card card">
        <div class="card-head">
          <div><div class="eyebrow">UPLOAD FILE</div><h2>文档入库</h2></div>
          <span class="count-pill">异步任务</span>
        </div>

        <div class="tab-row">
          <button :class="{ active: tab === 'file' }" @click="tab = 'file'; resetSteps()">文件上传</button>
          <button :class="{ active: tab === 'text' }" @click="tab = 'text'; resetSteps()">纯文本入库</button>
          <button :class="{ active: tab === 'url' }" @click="tab = 'url'; resetSteps()">在线链接导入</button>
        </div>

        <div class="form-row">
          <div class="field">
            <label>目标知识库</label>
            <select v-model="kbId" class="select">
              <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}（{{ k.doc_count }} 篇）</option>
            </select>
            <div class="form-hint" v-if="selectedKb">默认切分：{{ STRATEGY_LABEL[selectedKb.default_strategy] || selectedKb.default_strategy }} · {{ selectedKb.classification }} 密级</div>
          </div>
          <div class="field">
            <label>切分策略</label>
            <select v-model="strategy" class="select"><option v-for="s in strategies" :key="s.v" :value="s.v">{{ s.l }}</option></select>
          </div>
        </div>

        <template v-if="tab === 'file'">
          <div class="field" style="margin-bottom:0">
            <label>文件选择</label>
            <div class="dropzone" :class="{ drag }" role="button" tabindex="0" aria-label="选择或拖拽文件上传"
                 @click="openFilePicker" @keydown.enter.prevent="openFilePicker" @keydown.space.prevent="openFilePicker"
                 @dragover.prevent="drag = true" @dragleave.prevent="drag = false" @drop.prevent="onDrop">
              <div class="dz-ico"><Icon name="upload" :size="24" /></div>
              <div class="dz-title">拖拽文件到这里，或 <span style="color:var(--blue)">点击选择文件</span></div>
              <div class="dz-sub">支持单次最多 10 个文件（单个 ≤ 30MB）· PDF / DOCX / Markdown / TXT / CSV / XLSX / PPTX / HTML / 图片</div>
              <div class="dz-types"><span class="type-pill">PDF</span><span class="type-pill">DOCX</span><span class="type-pill">XLSX</span><span class="type-pill">PPTX</span><span class="type-pill">MD / TXT</span><span class="type-pill">PNG / JPG</span></div>
            </div>
            <input ref="fileInput" type="file" multiple hidden accept=".pdf,.docx,.doc,.md,.markdown,.txt,.csv,.tsv,.html,.xlsx,.xls,.pptx,.png,.jpg,.jpeg,.webp" @change="onPick" />
          </div>
          <div v-if="files.length" style="display:flex;flex-direction:column;gap:8px;margin-top:10px">
            <div v-for="(f, idx) in files" :key="`${f.name}-${f.size}-${f.lastModified}`" class="file-chip" style="margin-top:0">
              <div class="file-ico" :class="f.name.split('.').pop().toLowerCase()">{{ fileBadge(f.name.split('.').pop()).label }}</div>
              <div class="fc-main"><div class="fc-name">{{ f.name }}</div><div class="fc-meta">{{ fmtBytes(f.size) }} · 准备入库</div></div>
              <button class="icon-btn" :disabled="uploading" aria-label="移除文件" @click="removeFile(idx)"><Icon name="x" :size="15" /></button>
            </div>
          </div>
        </template>

        <template v-else-if="tab === 'text'">
          <div class="field"><label>文档标题</label><input v-model="textTitle" class="input" placeholder="例如：客户 FAQ / 产品说明" /></div>
          <div class="field"><label>文本内容</label><textarea v-model="textContent" class="textarea" style="min-height:180px" placeholder="粘贴制度、FAQ 或产品说明，支持 Markdown 标题与表格…" /></div>
        </template>

        <template v-else>
          <div class="field"><label>在线文档链接</label><input v-model="url" class="input" placeholder="支持语雀 / 飞书 Wiki & Docx / 腾讯文档链接" /></div>
          <div class="provider-tip" style="margin-bottom:10px">系统会自动识别链接所属平台，并复用「数据源管理」中已配置的凭证。若尚未配置凭证，请先到数据源管理添加。</div>
        </template>

        <div style="display:flex;align-items:center;gap:12px;margin-top:18px">
          <button class="btn primary" :disabled="!canUpload || uploading" @click="start">
            <span v-if="uploading" class="spin" />{{ uploading ? '正在处理…' : (tab === 'url' ? '开始导入链接' : (tab === 'file' && files.length > 1 ? `开始上传 ${files.length} 个文件` : '开始上传并解析')) }}
          </button>
          <span class="form-hint" v-if="job && uploading">{{ job.detail || job.stage }} · {{ job.progress }}%</span>
        </div>
        <div v-if="batchSummary.length > 1" style="margin-top:12px;display:flex;flex-direction:column;gap:6px">
          <div v-for="(item, idx) in batchSummary" :key="idx" style="display:flex;align-items:center;gap:8px;font-size:12.5px;padding:7px 10px;border-radius:10px;background:var(--bg-2);border:1px solid var(--line)">
            <span class="badge" :class="item.ok ? 'green' : 'red'">{{ item.ok ? '成功' : '失败' }}</span>
            <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:550">{{ item.name }}</span>
            <span v-if="item.ok" style="color:var(--muted);font-size:11.5px">{{ item.chunks }} Chunks</span>
            <span v-else style="color:var(--red);font-size:11.5px">{{ item.error }}</span>
            <button v-if="item.ok" class="btn xs soft" @click="router.push('/admin/chunks/' + item.id)">查看</button>
          </div>
        </div>

        <div v-if="dupNotice.length" class="form-hint" style="margin:10px 0;padding:10px 12px;background:var(--blue-soft);border:1px solid var(--blue-border);border-radius:12px">
          重复内容已跳过：<span v-for="d in dupNotice" :key="d.documentId" style="margin-right:8px">《{{ d.name }}》</span>
          <button class="btn xs soft" style="margin-left:6px" @click="router.push('/admin/chunks/' + dupNotice[0].documentId)">查看已入库版本</button>
        </div>
        <div v-if="job && (job.status === 'interrupted' || job.status === 'failed') && job.job_type !== 'upload'" class="form-hint" style="margin:10px 0;display:flex;align-items:center;gap:10px">
          <span>任务{{ job.status === 'interrupted' ? '因服务重启中断' : '失败' }}：{{ job.error || '未知原因' }}</span>
          <button class="btn xs soft" :disabled="uploading" @click="retryJob"><Icon name="refresh" :size="12" />重试任务</button>
        </div>
        <div v-if="result" class="result-box">
          <div style="display:flex;align-items:center;gap:9px">
            <span class="badge green"><Icon name="check" :size="12" />入库成功</span>
            <span style="font-size:12.5px;font-weight:650">{{ result.name }}</span>
          </div>
          <div class="result-grid">
            <div><div class="k">解析模式</div><div class="v" style="font-size:13px">{{ result.parse_mode === 'ocr' ? 'OCR 识别' : '原生解析' }}</div></div>
            <div><div class="k">Chunk</div><div class="v">{{ result.chunk_count }}</div></div>
            <div><div class="k">表格</div><div class="v">{{ result.table_count }}</div></div>
            <div><div class="k">Tokens（估算）</div><div class="v">{{ (result.token_count || 0).toLocaleString() }}</div></div>
          </div>
          <div style="margin-top:13px;display:flex;gap:8px;flex-wrap:wrap">
            <button class="btn sm soft" @click="router.push('/admin/chunks/' + result.id)"><Icon name="layers" :size="14" />查看 Chunk</button>
            <button class="btn sm" @click="router.push('/admin/retrieval')"><Icon name="search" :size="14" />去检索验证</button>
            <button class="btn sm ghost" @click="router.push('/admin/documents')">文档列表</button>
          </div>
          <div class="form-hint" style="margin-top:12px">路由判断：{{ result.meta?.routeReason || '原生解析链路' }}</div>
        </div>
      </div>

      <div class="pipeline-card card">
        <div class="eyebrow">PIPELINE</div>
        <div class="pipeline-title">异步任务进度</div>
        <div class="steps">
          <div v-for="(s, i) in steps" :key="s.key" class="step-item" :class="s.status">
            <div class="step-num">
              <Icon v-if="s.status === 'done'" name="check" :size="14" />
              <span v-else-if="s.status === 'running'" class="spin" />
              <Icon v-else-if="s.status === 'failed'" name="x" :size="14" />
              <span v-else>{{ i + 1 }}</span>
            </div>
            <div class="step-main">
              <div class="step-title">{{ s.title }}<span v-if="s.ms" class="step-ms">{{ s.ms }} ms</span></div>
              <div class="step-desc">{{ s.desc }}</div>
            </div>
          </div>
        </div>
        <div class="divider" />
        <div style="font-size:11.5px;color:var(--muted);line-height:1.8">
          <b style="color:var(--ink)">解析路由规则</b><br />
          PDF 逐页判断文本密度与内嵌图片，低密度页才走 OCR；DOCX / HTML / CSV / XLSX 自动还原结构化表格；表格块受保护并在超过 800 tokens 时按行拆分并重复表头。
        </div>
        <div class="recent-ingest">
          <div style="font-size:11px;font-weight:700;color:var(--muted);letter-spacing:.6px;margin-bottom:4px">最近入库</div>
          <div v-for="d in recent" :key="d.id" class="ri-row">
            <div class="file-ico" :class="d.ext" style="width:28px;height:28px;font-size:8.5px">{{ fileBadge(d.ext).label }}</div>
            <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ d.name }}</span>
            <span style="font-size:10px;color:var(--muted-2)">{{ fmtTime(d.updated_at) }}</span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
