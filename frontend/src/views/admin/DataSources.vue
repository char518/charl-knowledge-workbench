<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api, streamJobEvents } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast } from '../../store.js'

const route = useRoute()
const sources = ref([])
const kbs = ref([])
const loading = ref(true)
const editing = ref(null)
const deleting = ref(null)
const busy = ref(false)
const testingId = ref('')
const jobState = ref({})
const configText = ref('{}')

const providers = {
  yuque: {
    label: '语雀', badge: 'violet',
    fields: [['token', 'Personal / Team Token'], ['base_url', 'API Base URL（可选）']],
    tip: '在语雀「个人设置 → Token」创建 Token；支持自定义企业私有域名。'
  },
  feishu: {
    label: '飞书', badge: 'blue',
    fields: [['app_id', 'App ID'], ['app_secret', 'App Secret'], ['base_url', 'API Base URL（可选）']],
    tip: '需要 wiki:wiki:readonly、docx:document:readonly、drive:drive:readonly、sheets:spreadsheet:readonly、bitable:app:readonly 权限，并将应用机器人添加为知识空间/文件夹协作者。'
  },
  tencent_docs: {
    label: '腾讯文档', badge: 'green',
    fields: [['client_id', 'Client ID'], ['client_secret', 'Client Secret'], ['access_token', 'Access Token'], ['refresh_token', 'Refresh Token'], ['cookie', '企业登录态 Cookie（URL 导入兜底）']],
    tip: '推荐使用开放平台 OAuth2；未申请企业应用时，可填写合法登录态 Cookie 作为导出兜底。'
  }
}

const providerList = Object.entries(providers).map(([v, p]) => ({ value: v, ...p }))
const providerMeta = computed(() => providers[form.value.provider] || providers.yuque)
const configPlaceholder = computed(() => {
  if (form.value.provider === 'yuque') return '{"space_id": "your-namespace/repo"}'
  if (form.value.provider === 'feishu') return '{"space_id": "wiki-space-id", "sync_children": true, "ocr_images": true}'
  return '{"folder_id": "root", "export_url_template": "https://.../{doc_id}"}'
})

function blankForm(provider = 'yuque') {
  const fields = {}
  for (const [k] of providers[provider].fields) fields[k] = ''
  return { name: '', provider, kb_id: '', sync_cron: '', enabled: true, config: '', credentials: fields }
}

const form = ref(blankForm())

onMounted(async () => {
  await load()
  if (route.query.oauth === 'tencent') {
    if (route.query.status === 'ok') toast('腾讯文档授权成功', 'success')
    else toast(route.query.message || '腾讯文档授权失败', 'error')
  }
})

async function load() {
  loading.value = true
  try {
    const [s, k] = await Promise.all([api.sources(), api.kbs()])
    sources.value = s.sources || []
    kbs.value = k.knowledgeBases || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}

function openCreate() {
  const kb = kbs.value[0]?.id || ''
  form.value = blankForm('yuque')
  form.value.kb_id = kb
  configText.value = '{}'
  editing.value = { __new: true }
}
function openEdit(src) {
  const base = blankForm(src.provider)
  form.value = {
    ...base, name: src.name, kb_id: src.kb_id, sync_cron: src.sync_cron || '',
    enabled: src.enabled, credentials: base.credentials
  }
  configText.value = JSON.stringify(src.config || {}, null, 2)
  editing.value = src
}
function onProviderChange() {
  form.value.credentials = blankForm(form.value.provider).credentials
}
async function save() {
  if (!form.value.name.trim()) return toast('请填写数据源名称', 'error')
  if (!form.value.kb_id) return toast('请选择目标知识库', 'error')
  let cfg = {}
  try { cfg = JSON.parse(configText.value || '{}') } catch { return toast('配置 JSON 格式不正确', 'error') }
  const creds = {}
  for (const [k, v] of Object.entries(form.value.credentials || {})) {
    if (String(v || '').trim()) creds[k] = String(v).trim()
  }
  busy.value = true
  try {
    if (editing.value.__new) {
      await api.createSource({
        kb_id: form.value.kb_id, provider: form.value.provider, name: form.value.name.trim(),
        credentials: creds, config: cfg, sync_cron: form.value.sync_cron.trim(), enabled: form.value.enabled
      })
      toast('数据源已创建', 'success')
    } else {
      const payload = {
        kb_id: form.value.kb_id, name: form.value.name.trim(), config: cfg,
        sync_cron: form.value.sync_cron.trim(), enabled: form.value.enabled
      }
      if (Object.keys(creds).length) payload.credentials = creds
      await api.updateSource(editing.value.id, payload)
      toast('数据源已更新', 'success')
    }
    editing.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function doDelete() {
  if (!deleting.value) return
  busy.value = true
  try {
    await api.deleteSource(deleting.value.id)
    deleting.value = null
    toast('数据源已删除', 'success')
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function test(src) {
  testingId.value = src.id
  try {
    const res = await api.testSource(src.id)
    if (res.ok) toast(`连接成功${res.spaces ? ' · 可见 ' + res.spaces.length + ' 个空间' : ''}`, 'success')
    else toast(res.error || '连接失败', 'error')
  } catch (e) { toast(e.message, 'error') }
  finally { testingId.value = '' }
}
async function sync(src, force = false) {
  try {
    const res = await api.syncSource(src.id, force)
    const jid = res.jobId
    jobState.value = { ...jobState.value, [src.id]: { status: 'queued', progress: 0, detail: '已提交同步任务' } }
    streamJobEvents(jid, job => {
      jobState.value = { ...jobState.value, [src.id]: job }
      if (job.status === 'succeeded') {
        toast(`《${src.name}》同步完成`, 'success')
        load()
      } else if (job.status === 'failed') {
        toast(job.error || '同步失败', 'error')
      }
    }).catch(() => {})
  } catch (e) { toast(e.message, 'error') }
}
async function oauth(src) {
  try {
    const res = await api.tencentOAuthStart(src.id)
    window.open(res.authorize_url, '_blank', 'noopener')
  } catch (e) { toast(e.message, 'error') }
}
function statusTone(st) {
  if (st === 'succeeded') return 'green'
  if (st === 'failed') return 'red'
  if (st === 'running') return 'blue'
  return 'gray'
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="CONNECTORS" title="数据源管理">
      <template #actions>
        <button class="btn" @click="load"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn primary" @click="openCreate"><Icon name="plus" :size="15" />添加数据源</button>
      </template>
    </PageHeader>

    <div class="section-card card">
      <div class="card-head">
        <div>
          <div class="eyebrow">ONLINE DOCUMENTS</div>
          <h2>在线文档连接器</h2>
          <div class="sub">支持语雀、飞书（Wiki + Docx）、腾讯文档，支持手动同步、定时同步与内容增量比对（SHA-256 + version）。</div>
        </div>
        <span class="count-pill">{{ sources.length }} 个数据源</span>
      </div>

      <div v-if="loading" class="skeleton" style="height:140px;border-radius:16px" />
      <div v-else-if="!sources.length" class="empty-soft">
        <div class="big"><Icon name="link" :size="28" /></div>
        还未配置在线文档数据源，点击右上角「添加数据源」接入语雀 / 飞书 / 腾讯文档。
      </div>
      <div v-else class="source-list">
        <div v-for="s in sources" :key="s.id" class="source-item">
          <div class="source-item-main">
            <div class="source-item-ico"><Icon name="link" :size="18" /></div>
            <div style="min-width:0;flex:1">
              <div class="source-item-title">
                {{ s.name }}
                <span class="badge" :class="providerList.find(p => p.value === s.provider)?.badge || 'gray'">{{ providerList.find(p => p.value === s.provider)?.label || s.provider }}</span>
                <span class="badge" :class="s.enabled ? 'green' : 'gray'">{{ s.enabled ? '启用' : '停用' }}</span>
              </div>
              <div class="source-item-meta">
                <span>知识库：{{ s.kb_name }}</span><span>·</span>
                <span>凭证：{{ s.credentials_masked }}</span>
                <template v-if="s.sync_cron"><span>·</span><span>定时：{{ s.sync_cron }}</span></template>
                <template v-if="s.last_sync_at"><span>·</span><span>上次同步：{{ fmtTime(s.last_sync_at) }}</span></template>
              </div>
              <div v-if="jobState[s.id]" class="job-inline">
                <span class="badge" :class="statusTone(jobState[s.id].status)">{{ jobState[s.id].status }}</span>
                <div class="job-bar"><i :style="{ width: (jobState[s.id].progress || 0) + '%' }" /></div>
                <span class="job-detail">{{ jobState[s.id].detail || jobState[s.id].stage }}</span>
              </div>
              <div v-else-if="s.last_sync_status" class="source-item-meta">
                <span class="badge" :class="statusTone(s.last_sync_status)">上次同步：{{ s.last_sync_status }}</span>
                <span v-if="s.last_sync_error" style="color:#d92d20">{{ s.last_sync_error.slice(0, 120) }}</span>
              </div>
            </div>
          </div>
          <div class="source-item-actions">
            <button class="btn xs" :disabled="testingId === s.id" @click="test(s)"><span v-if="testingId === s.id" class="spin" /><Icon v-else name="zap" :size="12" />测试连接</button>
            <button class="btn xs primary" @click="sync(s)"><Icon name="refresh" :size="12" />立即同步</button>
            <button v-if="s.provider === 'tencent_docs'" class="btn xs" @click="oauth(s)">OAuth 授权</button>
            <button class="btn xs" @click="openEdit(s)"><Icon name="edit" :size="12" />编辑</button>
            <button class="btn xs danger" @click="deleting = s">删除</button>
          </div>
        </div>
      </div>
    </div>

    <Modal v-if="editing" :title="editing.__new ? '添加数据源' : '编辑数据源'" width="640px" @close="!busy && (editing = null)">
      <div class="form-row">
        <div class="field"><label>名称</label><input v-model="form.name" class="input" placeholder="例如：人事制度语雀库" /></div>
        <div class="field"><label>平台</label>
          <select v-model="form.provider" class="select" :disabled="!editing.__new" @change="onProviderChange">
            <option v-for="p in providerList" :key="p.value" :value="p.value">{{ p.label }}</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="field"><label>目标知识库</label>
          <select v-model="form.kb_id" class="select"><option value="">请选择知识库</option><option v-for="kb in kbs" :key="kb.id" :value="kb.id">{{ kb.name }}</option></select>
        </div>
        <div class="field"><label>定时同步（可选）</label><input v-model="form.sync_cron" class="input" placeholder="interval:3600 或 0 * * * *" /></div>
      </div>
      <div class="provider-tip">{{ providerMeta.tip }}</div>
      <div class="cred-grid">
        <div v-for="[key, label] in providerMeta.fields" :key="key" class="field">
          <label>{{ label }}</label>
          <input v-model="form.credentials[key]" class="input" type="password" autocomplete="new-password"
                 :placeholder="(!editing.__new && form.credentials[key] === '') ? '留空表示保持原值' : label" />
        </div>
      </div>
      <div class="field"><label>连接配置 JSON</label><textarea v-model="configText" class="textarea code-area" :placeholder="configPlaceholder" /></div>
      <label class="check-line"><input v-model="form.enabled" type="checkbox" /> 启用该数据源</label>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="save"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除数据源" width="440px" @close="deleting = null">
      <template #desc><p>删除数据源《{{ deleting.name }}》后，已同步的文档仍会保留，但不再支持增量同步。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" :disabled="busy" @click="doDelete">确认删除</button>
      </template>
    </Modal>
  </div>
</template>
