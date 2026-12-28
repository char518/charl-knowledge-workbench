<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast } from '../../store.js'

const route = useRoute()
const kbs = ref([])
const kbId = ref('kb_default')
const cases = ref([])
const docs = ref([])
const runs = ref([])
const lastRun = ref(null)
const loading = ref(false)
const running = ref(false)
const editing = ref(null)   // { __new: true } | case
const form = ref({ query: '', expectedDocId: '', expectedTerms: '', note: '' })
const deleting = ref(null)
const busy = ref(false)

onMounted(async () => {
  try { kbs.value = (await api.kbs()).knowledgeBases || [] } catch {}
  if (route.query.kb && kbs.value.some(k => k.id === route.query.kb)) kbId.value = route.query.kb
  else if (!kbs.value.some(k => k.id === kbId.value) && kbs.value.length) kbId.value = kbs.value[0].id
  await loadAll()
  if (route.query.query) {
    form.value = { query: String(route.query.query), expectedDocId: '', expectedTerms: '', note: '来自问答日志' }
    editing.value = { __new: true }
  }
})
watch(kbId, loadAll)

async function loadAll() {
  loading.value = true
  lastRun.value = null
  try {
    const [c, d, r] = await Promise.all([
      api.recallTests(kbId.value),
      api.documents({ kb_id: kbId.value, page: 1, pageSize: 200 }),
      api.recallRuns(kbId.value, 10)
    ])
    cases.value = c.cases || []
    docs.value = d.documents || []
    runs.value = r.runs || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
function openCreate() {
  form.value = { query: '', expectedDocId: '', expectedTerms: '', note: '' }
  editing.value = { __new: true }
}
function openEdit(c) {
  form.value = { query: c.query, expectedDocId: c.expected_doc_id || '', expectedTerms: (c.expected_terms || []).join('，'), note: c.note || '' }
  editing.value = c
}
async function saveCase() {
  const payload = {
    query: form.value.query.trim(),
    expectedDocId: form.value.expectedDocId || null,
    expectedTerms: form.value.expectedTerms.split(/[,，]/).map(t => t.trim()).filter(Boolean),
    note: form.value.note.trim()
  }
  if (!payload.query) return toast('请输入测试问题', 'error')
  if (!payload.expectedDocId && !payload.expectedTerms.length) return toast('至少设置期望文档或期望关键词', 'error')
  busy.value = true
  try {
    if (editing.value.__new) await api.createRecallTest(kbId.value, payload)
    else await api.updateRecallTest(editing.value.id, payload)
    toast('用例已保存', 'success')
    editing.value = null
    await loadAll()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function removeCase() {
  if (!deleting.value) return
  try {
    await api.deleteRecallTest(deleting.value.id)
    cases.value = cases.value.filter(c => c.id !== deleting.value.id)
    deleting.value = null
    toast('用例已删除', 'success')
  } catch (e) { toast(e.message, 'error') }
}
async function runAll() {
  if (!cases.value.length) return toast('请先添加用例', 'error')
  running.value = true
  try {
    const data = await api.runRecallTests(kbId.value)
    lastRun.value = data
    runs.value = (await api.recallRuns(kbId.value, 10)).runs || []
    toast(`运行完成：命中 ${data.run.hitCount}/${data.run.total}`, data.run.hitRate >= 0.8 ? 'success' : 'info')
  } catch (e) { toast(e.message, 'error') }
  finally { running.value = false }
}
async function openRun(r) {
  try {
    const data = await api.recallRunDetail(r.id)
    lastRun.value = { run: { ...data.run, hitCount: data.run.hit_count, hitRate: data.run.hit_rate, createdAt: data.run.created_at }, results: data.run.results }
  } catch (e) { toast(e.message, 'error') }
}
function docName(id) { return docs.value.find(d => d.id === id)?.name || id || '—' }
function resultOf(cid) { return lastRun.value?.results?.find(x => x.id === cid) }
function checkLabel(k) { return { doc: '期望文档', chunk: '期望Chunk', terms: '期望关键词' }[k] || k }
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="QUALITY LOOP" title="召回测试">
      <template #desc><p>按知识库维护黄金问题集，一键运行得到命中率报表；检索参数跟随该知识库的检索配置。</p></template>
      <template #actions>
        <select v-model="kbId" class="select" style="max-width:180px;height:40px">
          <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option>
        </select>
        <button class="btn" @click="openCreate"><Icon name="plus" :size="14" />添加用例</button>
        <button class="btn primary" :disabled="running || !cases.length" @click="runAll"><span v-if="running" class="spin" />{{ running ? '运行中' : '运行全部' }}</button>
      </template>
    </PageHeader>

    <div v-if="lastRun" class="card section-card">
      <div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap">
        <div>
          <div class="eyebrow">最近运行</div>
          <div style="font-size:30px;font-weight:700" :style="{ color: lastRun.run.hitRate >= 0.8 ? 'var(--green, #16a34a)' : lastRun.run.hitRate >= 0.5 ? '#d97706' : '#dc2626' }">
            {{ Math.round(lastRun.run.hitRate * 100) }}%
          </div>
          <div class="form-hint">命中 {{ lastRun.run.hitCount }}/{{ lastRun.run.total }} · {{ fmtTime(lastRun.run.createdAt) }}</div>
        </div>
        <div style="flex:1;min-width:260px;display:flex;flex-direction:column;gap:6px">
          <div v-for="x in lastRun.results" :key="x.id" class="rt-case" :class="x.hit ? 'ok' : 'bad'">
            <Icon :name="x.hit ? 'check' : 'x'" :size="12" />
            <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ x.query }}</span>
            <span class="form-hint" style="flex:none">
              <template v-for="(v, k) in x.checks" :key="k">{{ checkLabel(k) }}{{ v ? '✓' : '✗' }} </template>
            </span>
            <span v-if="!x.hit && x.topHits?.length" class="form-hint" style="flex:none">Top1: {{ x.topHits[0].docName }}</span>
          </div>
        </div>
      </div>
    </div>

    <section class="card section-card">
      <div class="section-head"><h3>测试用例（{{ cases.length }}）</h3></div>
      <div v-if="loading" style="padding:12px"><div v-for="i in 3" :key="i" class="skeleton" style="height:44px;margin-bottom:8px" /></div>
      <div v-else class="table-wrap">
        <table class="data-table" style="min-width:820px">
          <thead><tr><th>问题</th><th>期望文档</th><th>期望关键词</th><th>备注</th><th>最近结果</th><th style="width:90px">操作</th></tr></thead>
          <tbody>
            <tr v-for="c in cases" :key="c.id">
              <td style="max-width:280px;font-weight:550">{{ c.query }}</td>
              <td style="max-width:200px"><span v-if="c.expected_doc_id">{{ docName(c.expected_doc_id) }}</span><span v-else style="color:var(--muted-2)">—</span></td>
              <td><span v-for="t in c.expected_terms" :key="t" class="badge outline" style="font-size:9px;padding:1px 5px;margin-right:3px">{{ t }}</span><span v-if="!c.expected_terms?.length" style="color:var(--muted-2)">—</span></td>
              <td style="color:var(--muted);max-width:160px">{{ c.note || '—' }}</td>
              <td>
                <span v-if="resultOf(c.id)" class="badge" :class="resultOf(c.id).hit ? 'green' : 'red'">{{ resultOf(c.id).hit ? '命中' : '未命中' }}</span>
                <span v-else style="color:var(--muted-2)">未运行</span>
              </td>
              <td>
                <button class="icon-btn" title="编辑" @click="openEdit(c)"><Icon name="edit" :size="13" /></button>
                <button class="icon-btn" title="删除" @click="deleting = c"><Icon name="trash" :size="13" /></button>
              </td>
            </tr>
            <tr v-if="!cases.length"><td colspan="6"><div class="empty-row">还没有用例：添加「问题 + 期望命中的文档/关键词」，或在问答日志详情里一键加入</div></td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="card section-card">
      <div class="section-head"><h3>运行历史</h3></div>
      <div v-if="!runs.length" class="empty-soft">暂无运行记录</div>
      <div v-else style="display:flex;flex-direction:column;gap:6px">
        <button v-for="r in runs" :key="r.id" class="rt-history" @click="openRun(r)">
          <span class="badge" :class="r.hit_rate >= 0.8 ? 'green' : r.hit_rate >= 0.5 ? 'amber' : 'red'">{{ Math.round(r.hit_rate * 100) }}%</span>
          <span>{{ r.hit_count }}/{{ r.total }} 命中</span>
          <span style="flex:1"></span>
          <span style="color:var(--muted)">{{ fmtTime(r.created_at) }}</span>
        </button>
      </div>
    </section>

    <Modal v-if="editing" :title="editing.__new ? '添加召回用例' : '编辑召回用例'" width="560px" @close="!busy && (editing = null)">
      <div class="field"><label>测试问题</label><input v-model="form.query" class="input" placeholder="例如：一线城市住宿标准是多少？" /></div>
      <div class="field"><label>期望命中文档（可选）</label>
        <select v-model="form.expectedDocId" class="select"><option value="">不指定</option><option v-for="d in docs" :key="d.id" :value="d.id">{{ d.name }}</option></select>
      </div>
      <div class="field"><label>期望关键词（逗号分隔，需全部出现在命中内容中）</label><input v-model="form.expectedTerms" class="input" placeholder="550，住宿" /></div>
      <div class="field"><label>备注</label><input v-model="form.note" class="input" placeholder="场景说明" /></div>
      <div class="form-hint">期望文档与关键词至少填一项；运行使用该知识库的检索配置（模式/TopK/阈值/RRF-K/重排）。</div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="saveCase"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除用例" width="420px" @close="deleting = null">
      <template #desc><p>将删除用例「{{ deleting.query }}」，历史运行记录保留。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" @click="removeCase">确认删除</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.rt-case { display: flex; align-items: center; gap: 7px; font-size: 12px; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--line); }
.rt-case.ok { background: var(--green-soft); border-color: var(--green-border); color: var(--green-ink); }
.rt-case.bad { background: var(--red-soft); border-color: var(--red-border); color: var(--red-ink); }
.rt-history { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-2); color: var(--ink-2); cursor: pointer; font-size: 12px; text-align: left; }
.rt-history:hover { border-color: var(--blue-border); background: var(--surface-2); }
</style>
