<script setup>
import { useRouter } from 'vue-router'
import { computed, onActivated, onMounted, ref } from 'vue'
import { api } from '../lib/api.js'
import Icon from '../components/Icon.vue'
import PageHeader from '../components/PageHeader.vue'
import { store, refreshStats, formatNum } from '../store.js'
import { fmtTime, fileBadge } from '../lib/format.js'

const router = useRouter()
const readiness = ref(null)
const readinessOpen = ref(false)
const hoverDay = ref(null)

async function loadReadiness() {
  try { readiness.value = await api.readiness() } catch { readiness.value = null }
}
const failCount = computed(() => (readiness.value?.checks || []).filter(c => c.status === 'fail').length)
const warnCount = computed(() => (readiness.value?.checks || []).filter(c => c.status === 'warn').length)
onMounted(() => { refreshStats(true); loadReadiness() })
onActivated(() => { refreshStats(true); loadReadiness() })

const s = computed(() => store.stats || {})
const docs = computed(() => s.value.documents || {})
const logs = computed(() => s.value.queryLogs || {})
const ops = computed(() => s.value.ops || {})
const insRatePct = computed(() => ((ops.value.insufficientRate7d || 0) * 100).toFixed(1))
const recallHitPct = computed(() => ops.value.latestRecall ? Math.round((ops.value.latestRecall.hit_rate || 0) * 100) : null)
const recentDocs = computed(() => s.value.recentDocs || [])
const recentSessions = computed(() => s.value.recentSessions || [])
const activity = computed(() => s.value.activity || [])
const maxActivity = computed(() => Math.max(1, ...activity.value.map(a => Math.max(a.queries || 0, a.ingests || 0))))

// SVG 折线与面积路径（宽 280，高 66）
const chartPoints = computed(() => {
  const list = activity.value
  if (!list.length) return []
  const w = 280, h = 58, padX = 14, padY = 6
  const step = list.length > 1 ? (w - padX * 2) / (list.length - 1) : 0
  return list.map((a, i) => ({
    ...a,
    x: padX + i * step,
    qy: padY + (1 - (a.queries || 0) / maxActivity.value) * (h - padY * 2),
    iy: padY + (1 - (a.ingests || 0) / maxActivity.value) * (h - padY * 2),
    h
  }))
})
const queryLinePath = computed(() => chartPoints.value.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.qy.toFixed(1)}`).join(' '))
const queryAreaPath = computed(() => {
  const pts = chartPoints.value
  if (!pts.length) return ''
  return `${queryLinePath.value} L${pts[pts.length - 1].x.toFixed(1)},60 L${pts[0].x.toFixed(1)},60 Z`
})

const chain = computed(() => [
  { icon: 'scan', label: '文档解析与 OCR', num: docs.value.n || 0, hint: `${docs.value.ocr || 0} 份走 OCR 链路` },
  { icon: 'layers', label: '结构化切分', num: docs.value.chunks || 0, hint: `${s.value.tableChunks || 0} 个表格保护块` },
  { icon: 'database', label: '向量索引', num: docs.value.chunks || 0, hint: 'Milvus / 向量检索' },
  { icon: 'search', label: '混合召回', num: logs.value.n || 0, hint: 'Vector + BM25 + RRF' },
  { icon: 'chat', label: 'Agent 问答', num: s.value.messages || 0, hint: `${s.value.sessions || 0} 个会话` }
])
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:20px">
    <PageHeader title="总览看板">
      <template #desc><p>实时观测知识资产、检索质量、问答反馈与系统运行健康度。</p></template>
      <template #actions>
        <button class="btn" :disabled="store.refreshing" @click="refreshStats(false)"><span v-if="store.refreshing" class="spin" /><Icon v-else name="refresh" :size="14" />{{ store.refreshing ? '刷新中…' : '刷新数据' }}</button>
        <button class="btn" @click="router.push('/chat')"><Icon name="chat" :size="14" />打开问答门户</button>
        <button class="btn primary" @click="router.push('/admin/upload')"><Icon name="upload" :size="14" />导入文档</button>
      </template>
    </PageHeader>

    <section v-if="readiness" style="display:flex;flex-direction:column;gap:10px">
      <div class="readiness-strip" :class="readiness.productionReady ? 'ok' : readiness.ready ? 'warn' : 'fail'" role="button" tabindex="0" @click="readinessOpen = !readinessOpen" @keydown.enter="readinessOpen = !readinessOpen">
        <div class="readiness-strip-main">
          <span class="badge" :class="readiness.productionReady ? 'green' : readiness.ready ? 'amber' : 'red'">
            {{ readiness.productionReady ? '运行就绪' : readiness.ready ? `${warnCount} 项建议` : `${failCount} 项待修复` }}
          </span>
          <b>生产就绪体检</b>
          <span class="readiness-strip-sub">
            {{ readiness.productionReady ? '模型、向量索引、安全与存储配置均已通过检测' : (readinessOpen ? '已展开全部检查项，再次点击收起' : `点击展开查看 ${failCount + warnCount} 项检查结果与修复建议`) }}
          </span>
        </div>
        <div class="readiness-strip-actions" @click.stop>
          <button v-if="!readiness.productionReady" class="btn xs soft" @click="router.push('/admin/model-config')">模型配置</button>
          <button class="btn xs ghost" title="重新体检" aria-label="重新体检" @click="loadReadiness"><Icon name="refresh" :size="13" /></button>
          <button class="icon-btn" style="width:28px;height:28px" :aria-label="readinessOpen ? '收起' : '展开'" @click="readinessOpen = !readinessOpen">
            <Icon :name="readinessOpen ? 'chevron-down' : 'chevron-right'" :size="14" />
          </button>
        </div>
      </div>

      <section v-show="readinessOpen" class="section-card card readiness-panel">
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px">
          <div v-for="c in readiness.checks" :key="c.id" style="border:1px solid var(--line);border-radius:10px;padding:11px 13px;background:var(--bg-2)">
            <div style="display:flex;align-items:center;gap:8px">
              <span class="badge" :class="c.status === 'ok' ? 'green' : c.status === 'warn' ? 'amber' : 'red'">{{ c.status === 'ok' ? '通过' : c.status === 'warn' ? '建议' : '待修复' }}</span>
              <b style="font-size:12.5px;color:var(--ink)">{{ c.label }}</b>
            </div>
            <div class="form-hint" style="margin-top:5px;overflow-wrap:anywhere">{{ c.detail }}</div>
            <div v-if="c.fix" class="form-hint" style="margin-top:4px;color:var(--blue-ink);overflow-wrap:anywhere">→ {{ c.fix }}</div>
          </div>
        </div>
      </section>
    </section>

    <section class="ops-kpi-grid">
      <button class="ops-kpi-card" @click="router.push({ path: '/admin/logs', query: { insufficient: '1' } })">
        <div class="ops-kpi-top"><span>7 天拒答率</span><Icon name="alert" :size="14" style="color:var(--muted-2)" /></div>
        <div class="ops-kpi-val" :class="(ops.insufficientRate7d || 0) >= 0.3 ? 'bad' : (ops.insufficientRate7d || 0) >= 0.15 ? 'warn' : 'good'">
          {{ ops.queries7d ? `${insRatePct}%` : '—' }}
        </div>
        <div class="ops-kpi-sub">{{ ops.queries7d || 0 }} 次提问 · {{ ops.insufficient7d || 0 }} 次证据不足</div>
      </button>
      <button class="ops-kpi-card" @click="router.push('/admin/logs')">
        <div class="ops-kpi-top"><span>待处理反馈</span><Icon name="thumbs-down" :size="14" style="color:var(--muted-2)" /></div>
        <div class="ops-kpi-val" :class="(ops.pendingBadFeedback || 0) > 0 ? 'warn' : 'good'">{{ ops.pendingBadFeedback || 0 }}</div>
        <div class="ops-kpi-sub">累计赞 {{ ops.feedbackPos || 0 }} / 踩 {{ ops.feedbackNeg || 0 }}</div>
      </button>
      <button class="ops-kpi-card" @click="router.push({ path: '/admin/documents', query: ops.failedDocs ? { status: 'failed' } : {} })">
        <div class="ops-kpi-top"><span>异常文档</span><Icon name="files" :size="14" style="color:var(--muted-2)" /></div>
        <div class="ops-kpi-val" :class="(ops.failedDocs || 0) > 0 ? 'bad' : (ops.staleDocs || 0) > 0 ? 'warn' : 'good'">{{ (ops.failedDocs || 0) + (ops.staleDocs || 0) }}</div>
        <div class="ops-kpi-sub">失败 {{ ops.failedDocs || 0 }} · 过期 {{ ops.staleDocs || 0 }} · 失败源 {{ ops.sourcesFailed || 0 }}</div>
      </button>
      <button class="ops-kpi-card" @click="router.push('/admin/recall-tests')">
        <div class="ops-kpi-top"><span>最新召回命中率</span><Icon name="target" :size="14" style="color:var(--muted-2)" /></div>
        <div class="ops-kpi-val" :class="recallHitPct == null ? '' : recallHitPct >= 80 ? 'good' : recallHitPct >= 50 ? 'warn' : 'bad'">
          {{ recallHitPct != null ? `${recallHitPct}%` : '—' }}
        </div>
        <div class="ops-kpi-sub">
          {{ ops.latestRecall ? `命中 ${ops.latestRecall.hit_count}/${ops.latestRecall.total} · ${fmtTime(ops.latestRecall.created_at)}` : '尚未运行召回测试集' }}
        </div>
      </button>
    </section>

    <section class="asset-ribbon">
      <div class="asset-cell">
        <div class="asset-ico"><Icon name="files" :size="17" /></div>
        <div>
          <div class="asset-k">知识文档</div>
          <div class="asset-v">{{ formatNum(docs.n) }}</div>
          <div class="asset-sub">{{ docs.ready || 0 }} 份已就绪 · {{ docs.ocr || 0 }} OCR</div>
        </div>
      </div>
      <div class="asset-cell">
        <div class="asset-ico violet"><Icon name="layers" :size="17" /></div>
        <div>
          <div class="asset-k">切分 Chunk</div>
          <div class="asset-v">{{ formatNum(docs.chunks) }}</div>
          <div class="asset-sub">{{ s.tableChunks || 0 }} 表格块 · 均值 {{ s.avgChunkTokens || 0 }} tok</div>
        </div>
      </div>
      <div class="asset-cell">
        <div class="asset-ico amber"><Icon name="chat" :size="17" /></div>
        <div>
          <div class="asset-k">累计会话</div>
          <div class="asset-v">{{ formatNum(s.sessions) }}</div>
          <div class="asset-sub">{{ formatNum(s.messages) }} 条消息记录</div>
        </div>
      </div>
      <div class="asset-cell">
        <div class="asset-ico green"><Icon name="database" :size="17" /></div>
        <div>
          <div class="asset-k">知识库存储</div>
          <div class="asset-v">{{ ((s.storageBytes || 0) / 1024 / 1024).toFixed(1) }} MB</div>
          <div class="asset-sub">平均检索 {{ Math.round(logs.latency || 0) }} ms</div>
        </div>
      </div>
    </section>

    <section class="dash-grid">
      <div class="list-card card">
        <div class="card-head">
          <div><h2>最近文档</h2><div class="sub">最新入库与更新的知识资产</div></div>
          <button class="btn ghost sm" @click="router.push('/admin/documents')">查看全部<Icon name="chevron-right" :size="14" /></button>
        </div>
        <div class="doc-list">
          <div v-for="d in recentDocs" :key="d.id" class="doc-list-row">
            <div class="file-ico" :class="d.ext">{{ fileBadge(d.ext).label }}</div>
            <div class="doc-list-main">
              <div class="doc-list-name">{{ d.name }}</div>
              <div class="doc-list-meta">
                <span>{{ d.chunk_count }} chunks</span><span>·</span>
                <span :class="['mode-chip', d.status === 'failed' ? 'failed' : d.parse_mode]">{{ d.status === 'failed' ? '解析失败' : d.parse_mode === 'ocr' ? 'OCR' : '原生解析' }}</span>
                <span>·</span><span>{{ fmtTime(d.updated_at) }}</span>
              </div>
            </div>
            <button class="btn xs" @click="router.push('/admin/chunks/' + d.id)">切分</button>
          </div>
          <div v-if="!recentDocs.length" class="empty-soft"><div class="big"><Icon name="inbox" :size="26" /></div>还没有文档，先导入一份知识文档吧</div>
        </div>
      </div>

      <div class="list-card card">
        <div class="card-head">
          <div><h2>最近会话</h2><div class="sub">员工最新发起的问答记录</div></div>
          <button class="btn ghost sm" @click="router.push('/chat')">进入对话<Icon name="chevron-right" :size="14" /></button>
        </div>
        <div class="session-list">
          <button v-for="x in recentSessions" :key="x.id" class="session-row" @click="router.push('/chat/' + x.id)">
            <div class="session-title"><Icon name="chat" :size="13" style="color:var(--blue-ink)" />{{ x.title }}</div>
            <div class="session-meta"><span>{{ x.message_count }} 条消息</span><span>·</span><span>{{ fmtTime(x.updated_at) }}</span></div>
            <div class="session-snippet">{{ (x.last_answer || '尚未产生回答').replace(/[#>*\-]/g, ' ') }}</div>
          </button>
          <div v-if="!recentSessions.length" class="empty-soft"><div class="big"><Icon name="chat" :size="26" /></div>还没有会话，向助手提第一个问题吧</div>
        </div>
      </div>
    </section>

    <section class="chain-card card">
      <div class="card-head">
        <div>
          <h2>知识链路运行状态</h2>
          <div class="sub">从原始文档解析到带引用溯源回答的端到端实时可观测数据。</div>
        </div>
        <span class="count-pill">实时</span>
      </div>
      <div class="chain-flow">
        <template v-for="(n, i) in chain" :key="n.label">
          <div class="chain-node">
            <div class="node-top"><span class="node-icon"><Icon :name="n.icon" :size="16" /></span><i class="dot" /></div>
            <div class="node-num">{{ formatNum(n.num) }}</div>
            <div class="node-label">{{ n.label }}</div>
            <div style="font-size:10.5px;color:var(--muted-2);margin-top:5px">{{ n.hint }}</div>
          </div>
          <div v-if="i < chain.length - 1" class="chain-arrow"><Icon name="chevron-right" :size="15" /></div>
        </template>
      </div>
      <div class="quality-grid">
        <div class="mini-metric"><div class="k">平均检索耗时</div><div class="v">{{ Math.round(logs.latency || 0) }} ms</div></div>
        <div class="mini-metric"><div class="k">平均首条相对分</div><div class="v">{{ ((logs.score || 0) * 100).toFixed(0) }}<span style="font-size:12px">%</span></div></div>
        <div class="mini-metric"><div class="k">平均引用来源</div><div class="v">{{ (logs.sources || 0).toFixed(1) }}</div></div>
        <div class="activity-chart">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <span style="font-size:11px;color:var(--muted);font-weight:600">近 7 天趋势</span>
            <span class="chart-legend">
              <span><i style="background:var(--blue)" />查询</span>
              <span><i style="background:var(--green)" />入库</span>
              <span v-if="hoverDay" style="color:var(--ink);font-family:var(--mono)">{{ hoverDay.label }}：{{ hoverDay.queries }} 问 / {{ hoverDay.ingests }} 入</span>
              <span v-else style="color:var(--muted-2)">{{ logs.n || 0 }} 次累计</span>
            </span>
          </div>
          <div class="svg-chart-wrap" @mouseleave="hoverDay = null">
            <svg class="svg-chart" viewBox="0 0 280 68" preserveAspectRatio="none">
              <defs>
                <linearGradient id="dashAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stop-color="var(--blue)" stop-opacity="0.35" />
                  <stop offset="100%" stop-color="var(--blue)" stop-opacity="0.02" />
                </linearGradient>
              </defs>
              <line x1="10" y1="20" x2="270" y2="20" stroke="var(--line-2)" stroke-dasharray="3 3" />
              <line x1="10" y1="40" x2="270" y2="40" stroke="var(--line-2)" stroke-dasharray="3 3" />
              <path v-if="queryAreaPath" :d="queryAreaPath" fill="url(#dashAreaGrad)" />
              <path v-if="queryLinePath" :d="queryLinePath" fill="none" stroke="var(--blue)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              <g v-for="p in chartPoints" :key="p.day">
                <rect :x="p.x - 4" :y="Math.min(58, p.iy)" width="8" :height="Math.max(2, 60 - p.iy)" rx="2" fill="var(--green)" opacity="0.45" />
                <circle :cx="p.x" :cy="p.qy" :r="hoverDay?.day === p.day ? 4.2 : 2.6" fill="var(--blue-2)" stroke="var(--card)" stroke-width="1.5" />
                <rect :x="p.x - 18" y="0" width="36" height="68" fill="transparent" style="cursor:pointer" @mouseenter="hoverDay = p" />
              </g>
            </svg>
          </div>
          <div class="chart-labels"><span v-for="a in activity" :key="a.day">{{ a.label }}</span></div>
        </div>
      </div>
    </section>
  </div>
</template>
