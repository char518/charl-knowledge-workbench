<script setup>
import { useRoute, useRouter } from 'vue-router'
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import Icon from '../components/Icon.vue'
import PageHeader from '../components/PageHeader.vue'
import { api } from '../lib/api.js'
import { fileBadge, renderSnippet } from '../lib/format.js'
import { store, toast } from '../store.js'
const router = useRouter()


const query = ref('专业版一年多少钱？包含多少知识库容量？')
const mode = ref('hybrid')
const topK = ref(8)
const followKb = ref(false)
const tagFilter = ref('')
const route = useRoute()
const docFilter = ref(route.params.docId || '')
const docs = ref([])
const kbs = ref([])
const kbFilter = ref('')
const data = ref(null)
const loading = ref(false)
const elapsed = ref(0)
const samples = [
  '一线城市普通员工住宿标准是多少？',
  '客户 P1 故障多久内要恢复？',
  '混合检索的融合公式是什么？',
  '访客的临时通行卡可以进研发区吗？'
]

const top = computed(() => data.value?.hits?.[0])
const terms = computed(() => data.value?.terms || [])
const counts = computed(() => data.value?.counts || { chunks: 0, vector: 0, bm25: 0 })
const breakdown = computed(() => data.value?.breakdown || { vectorMs: 0, bm25Ms: 0 })
const evidenceGate = computed(() => data.value?.evidenceGate || null)
const coreTerms = computed(() => {
  const keys = evidenceGate.value?.keyTerms
  if (keys && keys.length) return keys
  return terms.value
})
const extraBigrams = computed(() => {
  const keys = new Set(coreTerms.value)
  return terms.value.filter(t => !keys.has(t))
})

onMounted(async () => {
  try {
    docs.value = (await api.documents({ page: 1, pageSize: 200 })).documents
    kbs.value = (await api.kbs()).knowledgeBases || []
  } catch {}
  run()
})
onActivated(async () => {
  try { docs.value = (await api.documents({ page: 1, pageSize: 200 })).documents } catch {}
  if (data.value && query.value.trim() && !loading.value) run()
})
watch(() => route.params.docId, id => {
  if (id) { docFilter.value = id; run() }
  else if (docFilter.value) { docFilter.value = ''; run() }
})

async function run(q) {
  if (q) query.value = q
  if (!query.value.trim() || loading.value) return
  loading.value = true
  const t0 = performance.now()
  try {
    data.value = await api.retrieval({ query: query.value, ...(followKb.value ? {} : { mode: mode.value, topK: topK.value }), docIds: docFilter.value ? [docFilter.value] : [], kbIds: kbFilter.value ? [kbFilter.value] : [], tags: tagFilter.value.split(/[,，]/).map(t => t.trim()).filter(Boolean) })
    elapsed.value = Math.round(performance.now() - t0)
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
function setMode(m) { mode.value = m; run() }
function openChunk(h) {
  sessionStorage.setItem('focusChunk', h.chunkId)
  router.push('/admin/chunks/' + h.docId)
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="RETRIEVAL LAB" title="检索调试">
      <template #actions>
        <button class="btn" @click="run()"><Icon name="refresh" :size="15" />重新检索</button>
        <button class="btn" @click="router.push('/admin/documents')"><Icon name="files" :size="15" />文档管理</button>
      </template>
    </PageHeader>

    <section class="retrieval-input-card card">
      <div class="eyebrow">HYBRID SEARCH</div>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:16px;margin:7px 0 16px">
        <h2 style="margin:0;font-size:23px;letter-spacing:-.7px">混合检索与召回观察</h2>
        <span class="count-pill retrieval-count" v-if="data">{{ data.took }} ms · {{ data.hits.length }} 条结果</span>
      </div>
      <div class="big-search">
        <div class="search-box">
          <Icon name="search" :size="20" />
          <input v-model="query" class="input" placeholder="输入问题，例如：专业版一年多少钱？" @keydown.enter="run()" />
          <button v-if="query" class="search-clear" aria-label="清空检索问题" @click="query = ''"><Icon name="x" :size="13" /></button>
        </div>
        <button class="btn primary" :disabled="loading || !query.trim()" @click="run()"><span v-if="loading" class="spin" />{{ loading ? '检索中' : '开始检索' }}</button>
      </div>
      <div class="retrieval-options">
        <div class="opt-group">检索模式
          <div class="seg">
            <button :disabled="loading || followKb" :class="{ active: mode === 'hybrid' }" @click="setMode('hybrid')">混合 · RRF</button>
            <button :disabled="loading || followKb" :class="{ active: mode === 'vector' }" @click="setMode('vector')">仅向量</button>
            <button :disabled="loading || followKb" :class="{ active: mode === 'bm25' }" @click="setMode('bm25')">仅 BM25</button>
          </div>
        </div>
        <div class="opt-group">TopK
          <select v-model.number="topK" class="mini-select" :disabled="loading || followKb" @change="run()">
            <option :value="4">4</option><option :value="8">8</option><option :value="12">12</option><option :value="20">20</option>
          </select>
        </div>
        <div class="opt-group">标签过滤
          <input v-model="tagFilter" class="input" style="width:150px;height:32px;font-size:12px" placeholder="财务，2026" :disabled="loading" @keydown.enter="run()" />
        </div>
        <div class="opt-group">知识库配置
          <button class="mini-toggle" :class="{ on: followKb }" :disabled="loading" title="开启后 topK/模式/阈值/RRF-K 跟随所选知识库的检索配置（单库作用域生效）" @click="followKb = !followKb; run()"><Icon name="settings" :size="12" /><span class="label">跟随 {{ followKb ? '开' : '关' }}</span></button>
        </div>
        <div class="opt-group">知识库
          <select v-model="kbFilter" class="mini-select" style="max-width:180px" :disabled="loading" @change="run()">
            <option value="">全部知识库</option>
            <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option>
          </select>
        </div>
        <div class="opt-group">文档范围
          <select v-model="docFilter" class="mini-select" style="max-width:230px" :disabled="loading" @change="run()">
            <option value="">全部文档</option>
            <option v-for="d in docs" :key="d.id" :value="d.id">{{ d.name }}</option>
          </select>
        </div>
      </div>
      <div class="sample-queries">
        <button v-for="s in samples" :key="s" class="sample-query" @click="run(s)">{{ s }}</button>
      </div>
    </section>

    <section class="retrieval-grid">
      <div class="result-list">
        <div v-if="data?.hits?.length" class="result-list-head">
          <span>召回结果</span><span>{{ data.hits.length }} 条 · 按融合分排序<span class="desktop-only"> · 可滚动查看</span></span>
        </div>
        <div v-if="loading && !data" class="card section-card"><div v-for="i in 3" :key="i" class="skeleton" style="height:120px;margin-bottom:12px" /></div>
        <div v-for="h in data?.hits || []" :key="h.chunkId" class="result-card">
          <div class="result-top">
            <div class="rank-badge">{{ h.rank }}</div>
            <div class="result-main">
              <div class="result-title">
                {{ h.docName }}
                <span class="badge" :class="h.type === 'table' ? 'amber' : 'blue'">{{ h.type === 'table' ? 'TABLE' : 'TEXT' }}</span>
                <span v-if="h.protected" class="badge violet">保护块</span>
              </div>
              <div class="result-meta">p.{{ h.page }} · {{ h.section || '正文' }} · Chunk #{{ h.idx }} · {{ h.tokens }} tokens</div>
            </div>
            <div style="display:flex;flex-direction:column;align-items:flex-end;gap:6px">
              <span style="font-size:10.5px;color:var(--muted);font-weight:650">相对融合分</span>
              <span style="font-size:18px;font-weight:760;color:var(--blue);letter-spacing:-.5px">{{ (h.scores.finalNorm * 100).toFixed(1) }}</span>
              <span style="font-size:9.5px;color:var(--muted-2);font-family:var(--mono)">RRF {{ h.scores.rrf.toFixed(4) }}</span>
            </div>
          </div>
          <div class="result-snippet rich-snippet" v-html="renderSnippet(h.content, terms, 5, 800)" />
          <div class="score-row">
            <div class="score"><div class="k"><span>向量相似度</span><b>{{ h.scores.vector.toFixed(3) }}</b></div><div class="bar"><i :style="{ width: (h.scores.vectorNorm * 100) + '%' }" /></div></div>
            <div class="score bm"><div class="k"><span>BM25 分</span><b>{{ h.scores.bm25.toFixed(1) }}</b></div><div class="bar"><i :style="{ width: (h.scores.bm25Norm * 100) + '%' }" /></div></div>
            <div class="score final"><div class="k"><span>RRF 融合</span><b>{{ h.scores.rrf.toFixed(4) }}</b></div><div class="bar"><i :style="{ width: (h.scores.finalNorm * 100) + '%' }" /></div></div>
          </div>
          <div class="result-tags">
            <span class="rank-move">向量排名 #{{ h.ranks.vector || '—' }}</span>
            <span class="rank-move">BM25 排名 #{{ h.ranks.bm25 || '—' }}</span>
            <span class="rank-move">融合排名 #{{ h.rank }}</span>
            <span style="flex:1" />
            <button class="btn xs" @click="openChunk(h)"><Icon name="layers" :size="12" />查看 Chunk</button>
          </div>
        </div>
        <div v-if="data && !data.hits.length" class="card section-card"><div class="empty-soft"><div class="big"><Icon name="search" :size="28" /></div>没有召回结果，尝试更换关键词或清空文档范围</div></div>
      </div>

      <aside class="side-sticky">
        <div class="chain-panel card">
          <div class="eyebrow">OBSERVABILITY</div>
          <h3>本轮检索链路</h3>
          <div style="margin-top:10px">
            <div class="chain-step"><span class="cs-ico"><Icon name="search" :size="13" /></span><div class="cs-main"><div class="cs-k">向量召回</div><div class="cs-v">{{ counts.vector }} 条候选 · {{ breakdown.vectorMs }} ms</div></div></div>
            <div class="chain-step"><span class="cs-ico"><Icon name="zap" :size="13" /></span><div class="cs-main"><div class="cs-k">BM25 召回</div><div class="cs-v">{{ counts.bm25 }} 条候选 · {{ breakdown.bm25Ms }} ms</div></div></div>
            <div class="chain-step"><span class="cs-ico"><Icon name="activity" :size="13" /></span><div class="cs-main"><div class="cs-k">RRF 融合</div><div class="cs-v">Top {{ data?.topK || topK }} · 总耗时 {{ data?.took || 0 }} ms</div></div></div>
            <div class="chain-step"><span class="cs-ico"><Icon name="database" :size="13" /></span><div class="cs-main"><div class="cs-k">参与检索</div><div class="cs-v">{{ counts.chunks }} 个启用 Chunk</div></div></div>
          </div>
          <div v-if="followKb && data?.kbConfig && Object.keys(data.kbConfig).length" class="form-hint" style="margin-top:8px">
            KB 配置生效：<template v-if="data.kbConfig.topK">topK {{ data.kbConfig.topK }} · </template><template v-if="data.kbConfig.mode">{{ data.kbConfig.mode }} · </template><template v-if="data.kbConfig.minScore">阈值 {{ data.kbConfig.minScore }} · </template><template v-if="data.kbConfig.rrfK">RRF-K {{ data.kbConfig.rrfK }} · </template><template v-if="data.kbConfig.rerank === false">重排关</template>
          </div>
          <div v-else-if="followKb && data" class="form-hint" style="margin-top:8px">当前作用域无 KB 级配置（多库或未配置），使用全局默认。</div>
          <div class="formula">score = 1 / ({{ data?.kbConfig?.rrfK || 60 }} + rank_vector)<br />&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;+ 1 / ({{ data?.kbConfig?.rrfK || 60 }} + rank_bm25)</div>
          <div style="font-size:10.5px;color:var(--muted);line-height:1.6;margin-top:10px">RRF 不依赖分数绝对值，只依赖排名，可稳定融合语义召回与关键词召回。</div>
        </div>

        <div v-if="evidenceGate" class="chain-panel card">
          <div class="eyebrow">EVIDENCE GATE</div>
          <h3>证据门控诊断</h3>
          <div style="margin-top:10px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span class="badge" :class="evidenceGate.sufficient ? 'green' : 'amber'">{{ evidenceGate.sufficient ? '可作答' : '证据不足 · 拒答' }}</span>
            <span class="form-hint" style="margin:0">{{ evidenceGate.mode === 'literal' ? '关键词门控' : evidenceGate.mode === 'coverage' ? '覆盖率门控' : '语义 + 关键词门控' }}<template v-if="evidenceGate.hashMode"> · hash 向量</template></span>
          </div>
          <div class="form-hint" style="margin-top:8px;line-height:1.6">{{ evidenceGate.reason }}</div>
          <div class="gate-terms">
            <span class="form-hint" style="width:100%;margin:0 0 4px">关键主题词（蓝=命中，灰=缺失）</span>
            <span v-for="t in evidenceGate.keyTerms || []" :key="t" class="term-chip" :class="{ hot: (evidenceGate.matchedKeyTerms || []).includes(t), miss: !(evidenceGate.matchedKeyTerms || []).includes(t) }">{{ t }}</span>
            <span v-if="!(evidenceGate.keyTerms || []).length" class="form-hint" style="margin:0">未提取到有效主题词（问题只包含疑问词 / 泛词）</span>
          </div>
          <div class="form-hint" style="margin-top:8px">加权覆盖率 {{ Math.round((evidenceGate.topKeyCoverage || 0) * 100) }}% · BM25 {{ (evidenceGate.topBm25 || 0).toFixed(2) }} · 向量 {{ (evidenceGate.topVector || 0).toFixed(3) }} · 候选 {{ evidenceGate.candidates ?? (data?.hits?.length || 0) }}</div>
        </div>

        <div class="chain-panel card">
          <div class="eyebrow">QUERY TERMS</div>
          <h3>查询词切分</h3>
          <div class="term-cloud">
            <span v-for="t in coreTerms" :key="t" class="term-chip" :class="{ hot: top?.keywords?.includes(t) }">{{ t }}</span>
            <span v-if="!coreTerms.length" class="form-hint" style="margin:0">暂无有效切词</span>
          </div>
          <details v-if="extraBigrams.length" style="margin-top:10px">
            <summary style="cursor:pointer;font-size:11px;color:var(--muted-2);user-select:none">查看 BM25 二元辅助切词（{{ extraBigrams.length }}）</summary>
            <div class="term-cloud" style="margin-top:8px">
              <span v-for="t in extraBigrams" :key="t" class="term-chip" style="opacity:.72">{{ t }}</span>
            </div>
          </details>
          <div style="font-size:10.5px;color:var(--muted);line-height:1.65;margin-top:12px">优先展示核心主题词；二元切词用于 BM25 命中标题词与专有名词，向量召回补齐语义近似表达。</div>
        </div>

        <div v-if="top" class="chain-panel card">
          <div class="eyebrow">TOP HIT</div>
          <h3>最佳命中</h3>
          <div style="margin-top:10px;display:flex;align-items:center;gap:10px">
            <div class="file-ico" :class="top.ext">{{ fileBadge(top.ext).label }}</div>
            <div style="min-width:0"><div style="font-size:12px;font-weight:650;line-height:1.4">{{ top.docName }}</div><div style="font-size:10.5px;color:var(--muted-2);margin-top:3px">p.{{ top.page }} · #{{ top.idx }}</div></div>
          </div>
          <div style="margin-top:12px;display:flex;align-items:baseline;gap:8px">
            <span style="font-size:30px;font-weight:780;color:var(--green);letter-spacing:-1px">{{ (top.scores.finalNorm * 100).toFixed(1) }}</span>
            <span style="font-size:10.5px;color:var(--muted)">相对融合分</span>
          </div>
        </div>
      </aside>
    </section>
  </div>
</template>
