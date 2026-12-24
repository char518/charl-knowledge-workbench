<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api, downloadLogs } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast } from '../../store.js'

const route = useRoute()
const router = useRouter()
const correcting = ref(false)
const corrText = ref('')
const corrAddKb = ref(true)
const corrBusy = ref(false)

const tab = ref('logs')
const tabTitle = computed(() => ({ logs: '问答日志', events: '入库事件', audit: '登录审计', usage: '用量统计' }[tab.value] || '问答日志'))
const logs = ref([])
const events = ref([])
const audit = ref([])
const auditEvents = ref([])
const auditFilter = ref('')
const usage = ref(null)
const usageDays = ref(30)
const opsLoading = ref(false)
const AUDIT_LABEL = { login_success: '登录成功', login_failed: '登录失败', login_locked: '登录锁定', login_disabled: '账号停用', logout: '退出登录', password_changed: '修改密码', password_change_failed: '改密失败', api_key_created: '创建 API Key', api_key_updated: '更新 API Key', api_key_rotated: '轮换 API Key', api_key_deleted: '删除 API Key', im_bot_created: '接入 IM 机器人', im_bot_updated: '更新 IM 机器人', im_bot_deleted: '删除 IM 机器人', branding_updated: '更新品牌配置' }
const AUDIT_TONE = { login_success: 'green', login_failed: 'red', login_locked: 'red', login_disabled: 'amber', logout: 'gray', password_changed: 'blue', password_change_failed: 'red', api_key_created: 'blue', api_key_updated: 'blue', api_key_rotated: 'amber', api_key_deleted: 'red', im_bot_created: 'blue', im_bot_updated: 'blue', im_bot_deleted: 'red', branding_updated: 'violet' }
watch(tab, t => { if (t === 'audit' && !audit.value.length) loadAudit(); if (t === 'usage' && !usage.value) loadUsage() })
async function loadAudit() {
  opsLoading.value = true
  try {
    const data = await api.audit({ pageSize: 100, ...(auditFilter.value ? { event: auditFilter.value } : {}) })
    audit.value = data.audit || []
    auditEvents.value = data.events || []
  } catch (e) { toast(e.message, 'error') }
  finally { opsLoading.value = false }
}
async function loadUsage() {
  opsLoading.value = true
  try { usage.value = await api.usage(usageDays.value) }
  catch (e) { toast(e.message, 'error') }
  finally { opsLoading.value = false }
}
const loading = ref(true)
const insufficient = ref(typeof route.query.insufficient === 'string' ? route.query.insufficient : '')
const detail = ref(null)

onMounted(load)
async function exportCsv() {
  try {
    const params = { limit: 5000 }
    if (insufficient.value !== '') params.insufficient = insufficient.value
    await downloadLogs(params)
    toast('CSV 已导出', 'success')
  } catch (e) { toast(e.message, 'error') }
}
async function load() {
  loading.value = true
  try {
    const params = { limit: 100 }
    if (insufficient.value !== '') params.insufficient = insufficient.value
    const [l, e] = await Promise.all([api.logs(params), api.events()])
    logs.value = l.logs || []
    events.value = e.events || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
function openCorrection() {
  correcting.value = true
  corrText.value = ''
  corrAddKb.value = true
}
async function saveCorrection() {
  if (!detail.value?.message_id) return toast('该日志缺少消息关联，无法纠正', 'error')
  if (corrText.value.trim().length < 2) return toast('请输入纠正后的回答', 'error')
  corrBusy.value = true
  try {
    const r = await api.correctMessage(detail.value.message_id, { correctedAnswer: corrText.value.trim(), addToKb: corrAddKb.value })
    detail.value.corrected_answer = corrText.value.trim()
    detail.value.correction_chunk_id = r.correction.chunkId
    correcting.value = false
    toast(r.correction.chunkId ? '已纠正并沉淀为 QA 知识' : '已记录纠正', 'success')
    load()
  } catch (e) { toast(e.message, 'error') }
  finally { corrBusy.value = false }
}
function addToRecall() {
  let kb = 'kb_default'
  try { kb = (JSON.parse(detail.value.kb_ids || '[]')[0]) || kb } catch {}
  router.push({ path: '/admin/recall-tests', query: { kb, query: detail.value.question } })
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="OBSERVABILITY" :title="tabTitle">
      <template #actions>
        <button class="btn" @click="load"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn" @click="exportCsv"><Icon name="download" :size="15" />导出 CSV</button>
      </template>
    </PageHeader>

    <section class="section-card card">
      <div class="card-head">
        <div><div class="eyebrow">QUALITY & FEEDBACK</div><h2>问答记录与入库事件</h2><div class="sub">追踪每个问题命中的来源、拒答情况、员工赞踩反馈以及文档入库阶段事件。</div></div>
        <div class="seg">
          <button :class="{ active: tab === 'logs' }" @click="tab = 'logs'">问答日志 {{ logs.length }}</button>
          <button :class="{ active: tab === 'events' }" @click="tab = 'events'">入库事件 {{ events.length }}</button>
          <button :class="{ active: tab === 'audit' }" @click="tab = 'audit'">登录审计</button>
          <button :class="{ active: tab === 'usage' }" @click="tab = 'usage'">用量统计</button>
        </div>
      </div>

      <template v-if="tab === 'logs'">
        <div class="table-toolbar" style="padding:0 0 14px">
          <div class="seg">
            <button :class="{ active: insufficient === '' }" @click="insufficient = ''; load()">全部</button>
            <button :class="{ active: insufficient === '1' }" @click="insufficient = '1'; load()">拒答 / 证据不足</button>
            <button :class="{ active: insufficient === '0' }" @click="insufficient = '0'; load()">正常回答</button>
          </div>
          <span style="flex:1"></span>
          <span class="form-hint">点击行查看完整问答与来源数量</span>
        </div>
        <div class="table-wrap">
          <table class="data-table" style="min-width:960px">
            <thead><tr><th>时间</th><th>员工</th><th>问题</th><th>来源</th><th>耗时</th><th>拒答</th><th>反馈</th></tr></thead>
            <tbody>
              <tr v-for="l in logs" :key="l.id" style="cursor:pointer" @click="detail = l">
                <td style="white-space:nowrap;color:var(--muted)">{{ fmtTime(l.created_at) }}</td>
                <td>{{ l.user_name || '—' }}</td>
                <td style="max-width:360px"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:550">{{ l.question }}</div><span v-if="l.research" class="badge violet" style="font-size:9px;padding:1px 5px;margin-top:2px">深度研究</span></td>
                <td>{{ l.source_count }}</td>
                <td style="font-family:var(--mono);font-size:11px">{{ l.latency_ms }} ms</td>
                <td><span class="badge" :class="l.insufficient ? 'amber' : 'green'">{{ l.insufficient ? '证据不足' : '正常' }}</span></td>
                <td>
                  <span v-if="l.feedback === 1" class="badge green"><Icon name="thumbs-up" :size="10" />有帮助</span>
                  <span v-else-if="l.feedback === -1" class="badge red"><Icon name="thumbs-down" :size="10" />需改进</span>
                  <span v-else style="color:var(--muted-2)">—</span>
                  <span v-if="l.corrected_answer" class="badge violet" style="margin-left:4px">已纠正</span>
                </td>
              </tr>
              <tr v-if="!logs.length"><td colspan="7"><div class="empty-row">暂无问答日志</div></td></tr>
            </tbody>
          </table>
        </div>
      </template>

      <template v-else-if="tab === 'audit'">
        <div class="filter-row" style="margin-bottom:10px">
          <select v-model="auditFilter" class="mini-select" @change="loadAudit()">
            <option value="">全部事件</option>
            <option v-for="e in auditEvents" :key="e" :value="e">{{ AUDIT_LABEL[e] || e }}</option>
          </select>
          <span class="form-hint">登录 / 锁定 / 改密与 API Key 等安全事件留痕</span>
        </div>
        <div class="table-wrap">
          <table class="data-table" style="min-width:760px">
            <thead><tr><th>时间</th><th>用户</th><th>事件</th><th>IP</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="a in audit" :key="a.id">
                <td style="white-space:nowrap;color:var(--muted)">{{ fmtTime(a.created_at) }}</td>
                <td>{{ a.username || '—' }}</td>
                <td><span class="badge" :class="AUDIT_TONE[a.event] || 'gray'">{{ AUDIT_LABEL[a.event] || a.event }}</span></td>
                <td style="font-family:var(--mono);font-size:11px">{{ a.ip || '—' }}</td>
                <td style="color:var(--muted);max-width:320px">{{ a.detail || '—' }}</td>
              </tr>
              <tr v-if="!audit.length"><td colspan="5"><div class="empty-row">暂无审计记录</div></td></tr>
            </tbody>
          </table>
        </div>
      </template>

      <template v-else-if="tab === 'usage'">
        <div class="filter-row" style="margin-bottom:10px">
          <select v-model.number="usageDays" class="mini-select" @change="loadUsage()">
            <option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option>
          </select>
          <span class="form-hint">token 来自回答元数据；成本按 USAGE_PRICE_PER_1K 环境变量估算（0=未配置）</span>
        </div>
        <div v-if="opsLoading && !usage" class="skeleton" style="height:120px" />
        <template v-else-if="usage">
          <div class="ops-kpi-grid" style="margin-bottom:14px">
            <div class="ops-kpi-card static">
              <div class="ops-kpi-top"><span>提问总数</span></div>
              <div class="ops-kpi-val">{{ usage.totals.questions }}</div>
              <div class="ops-kpi-sub">最近 {{ usageDays }} 天累计提问</div>
            </div>
            <div class="ops-kpi-card static">
              <div class="ops-kpi-top"><span>拒答 / 证据不足</span></div>
              <div class="ops-kpi-val" :class="usage.totals.refusalRate >= 0.3 ? 'bad' : usage.totals.refusalRate >= 0.15 ? 'warn' : 'good'">{{ usage.totals.refused }}</div>
              <div class="ops-kpi-sub">占全部提问 {{ Math.round(usage.totals.refusalRate * 100) }}%</div>
            </div>
            <div class="ops-kpi-card static">
              <div class="ops-kpi-top"><span>Token 消耗</span></div>
              <div class="ops-kpi-val">{{ usage.totals.tokens.toLocaleString() }}</div>
              <div class="ops-kpi-sub">来自回答元数据统计</div>
            </div>
            <div class="ops-kpi-card static">
              <div class="ops-kpi-top"><span>估算成本</span></div>
              <div class="ops-kpi-val" style="font-size:20px">{{ usage.totals.estimatedCost == null ? '未配置单价' : '¥' + usage.totals.estimatedCost }}</div>
              <div class="ops-kpi-sub">按 USAGE_PRICE_PER_1K 估算（0=未配置）</div>
            </div>
          </div>
          <div class="table-wrap" style="margin-bottom:14px">
            <table class="data-table" style="min-width:680px">
              <thead><tr><th>日期</th><th>提问</th><th>拒答</th><th>拒答率</th><th>平均耗时</th><th>Tokens</th></tr></thead>
              <tbody>
                <tr v-for="d in usage.daily" :key="d.date">
                  <td style="white-space:nowrap">{{ d.date }}</td>
                  <td>{{ d.questions }}</td>
                  <td>{{ d.refused }}</td>
                  <td><span class="badge" :class="d.refusalRate > 0.3 ? 'amber' : 'green'">{{ Math.round(d.refusalRate * 100) }}%</span></td>
                  <td style="font-family:var(--mono);font-size:11px">{{ d.avgMs }} ms</td>
                  <td>{{ d.tokens.toLocaleString() }}</td>
                </tr>
                <tr v-if="!usage.daily.length"><td colspan="6"><div class="empty-row">该时间段暂无问答</div></td></tr>
              </tbody>
            </table>
          </div>
          <div class="table-wrap">
            <table class="data-table" style="min-width:560px">
              <thead><tr><th>用户</th><th>提问</th><th>拒答</th><th>Tokens</th></tr></thead>
              <tbody>
                <tr v-for="u in usage.users" :key="u.user_id || u.username">
                  <td>{{ u.display_name || u.username || '未知用户' }}</td>
                  <td>{{ u.n }}</td>
                  <td>{{ u.refused }}</td>
                  <td>{{ (u.tokens || 0).toLocaleString() }}</td>
                </tr>
                <tr v-if="!usage.users.length"><td colspan="4"><div class="empty-row">暂无用户数据</div></td></tr>
              </tbody>
            </table>
          </div>
        </template>
      </template>

      <template v-else>
        <div class="table-wrap">
          <table class="data-table" style="min-width:820px">
            <thead><tr><th>时间</th><th>文档</th><th>阶段</th><th>状态</th><th>耗时</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="ev in events" :key="ev.id">
                <td style="white-space:nowrap;color:var(--muted)">{{ fmtTime(ev.created_at) }}</td>
                <td>{{ ev.doc_name || '—' }}</td>
                <td><span class="badge outline">{{ ev.stage }}</span></td>
                <td><span class="badge" :class="ev.status === 'done' || ev.status === 'ready' ? 'green' : ev.status === 'failed' ? 'red' : 'blue'">{{ ev.status }}</span></td>
                <td style="font-family:var(--mono);font-size:11px">{{ ev.ms ? ev.ms + ' ms' : '—' }}</td>
                <td style="color:var(--muted);max-width:420px">{{ ev.detail }}</td>
              </tr>
              <tr v-if="!events.length"><td colspan="6"><div class="empty-row">暂无入库事件</div></td></tr>
            </tbody>
          </table>
        </div>
      </template>
    </section>

    <Modal v-if="detail" title="问答详情" width="720px" @close="detail = null">
      <div class="detail-qa">
        <div class="qa-label">员工问题</div>
        <div class="qa-question">{{ detail.question }}</div>
        <div class="qa-label">助手回答</div>
        <div class="qa-answer">{{ detail.answer }}</div>
      </div>
      <div class="meta-grid" style="margin-top:16px">
        <div class="meta-item"><div class="k">来源数量</div><div class="v">{{ detail.source_count }}</div></div>
        <div class="meta-item"><div class="k">耗时</div><div class="v">{{ detail.latency_ms }} ms</div></div>
        <div class="meta-item"><div class="k">检索模式</div><div class="v">{{ detail.mode }}</div></div>
        <div v-if="detail.research" class="meta-item"><div class="k">回答模式</div><div class="v">深度研究（Agentic RAG）</div></div>
        <div class="meta-item"><div class="k">员工反馈</div><div class="v">{{ detail.feedback === 1 ? '有帮助' : detail.feedback === -1 ? '需改进' : '未反馈' }}</div></div>
      </div>
      <div v-if="detail.corrected_answer" style="margin-top:14px;padding:12px 14px;border:1px solid #ddd6fe;background:#f5f3ff;border-radius:12px">
        <div class="qa-label" style="color:#6d28d9">管理员纠正</div>
        <div class="qa-answer">{{ detail.corrected_answer }}</div>
        <div v-if="detail.correction_chunk_id" class="form-hint" style="margin-top:6px">已沉淀为 QA 知识，可被后续检索命中</div>
      </div>
      <div v-if="correcting" style="margin-top:14px">
        <div class="field"><label>纠正后的回答</label><textarea v-model="corrText" class="textarea" style="min-height:110px" placeholder="写出正确答案；勾选下方选项会同时沉淀为 QA 知识进入知识库" /></div>
        <label class="check-line"><input v-model="corrAddKb" type="checkbox" /> 同时沉淀为 QA 知识（进入该会话所属知识库，后续问答可检索）</label>
      </div>
      <template #footer>
        <button class="btn" @click="addToRecall"><Icon name="target" :size="13" />加入召回测试</button>
        <button v-if="!correcting" class="btn" @click="openCorrection"><Icon name="edit" :size="13" />纠正回答</button>
        <button v-else class="btn primary" :disabled="corrBusy" @click="saveCorrection"><span v-if="corrBusy" class="spin" />保存纠正</button>
        <button class="btn" @click="detail = null; correcting = false">关闭</button>
      </template>
    </Modal>
  </div>
</template>
