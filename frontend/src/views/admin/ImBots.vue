<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api, API_BASE } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast } from '../../store.js'

const bots = ref([])
const kbs = ref([])
const loading = ref(true)
const editing = ref(null)
const deleting = ref(null)
const testing = ref(null)
const testQuery = ref('')
const testBusy = ref(false)
const testResult = ref(null)
const busy = ref(false)

const PROVIDERS = {
  feishu: {
    label: '飞书',
    badge: 'blue',
    desc: '在飞书开放平台创建企业自建应用并开启机器人能力，将下方回调地址配置为事件订阅地址（im.message.receive_v1）。',
    fields: [
      { key: 'app_id', label: 'App ID', placeholder: 'cli_xxxxxxxx' },
      { key: 'app_secret', label: 'App Secret', placeholder: '留空保持原有密钥', secret: true },
      { key: 'verification_token', label: 'Verification Token（可选）', placeholder: '事件订阅校验 Token', secret: true },
      { key: 'encrypt_key', label: 'Encrypt Key（可选）', placeholder: '事件加密密钥，开启加密时必填', secret: true },
      { key: 'base_url', label: 'API Base URL（可选）', placeholder: '默认 https://open.feishu.cn' }
    ]
  },
  dingtalk: {
    label: '钉钉',
    badge: 'green',
    desc: '在钉钉开放平台创建企业内部应用并添加机器人，将下方地址配置为消息接收地址；配置 App Secret 后将自动校验 HMAC-SHA256 签名。',
    fields: [
      { key: 'app_secret', label: 'App Secret（签名校验）', placeholder: '留空保持原有密钥', secret: true },
      { key: 'app_key', label: 'App Key / Client ID（可选）', placeholder: '用于管理标识' }
    ]
  }
}

const form = ref(blankForm('feishu'))
function blankForm(provider = 'feishu') {
  return {
    name: '', provider, kbIds: [], rateLimit: 60,
    greeting: '', showSources: true, enabled: true, credentials: {}
  }
}
const activeProviderMeta = computed(() => PROVIDERS[form.value.provider] || PROVIDERS.feishu)
const kbName = id => kbs.value.find(k => k.id === id)?.name || id
const kbText = b => (b.kb_ids || []).length ? b.kb_ids.map(kbName).join('、') : '全部公共库'
const fullWebhook = b => `${API_BASE || window.location.origin}${b.webhook_path}`

onMounted(load)
async function load() {
  loading.value = true
  try {
    const [b, k] = await Promise.all([api.imBots(), api.kbs()])
    bots.value = b.bots || []
    kbs.value = k.knowledgeBases || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}

function openCreate(provider = 'feishu') {
  form.value = blankForm(provider)
  editing.value = { __new: true }
}
function openEdit(b) {
  form.value = {
    name: b.name, provider: b.provider, kbIds: [...(b.kb_ids || [])],
    rateLimit: b.rate_limit, greeting: b.greeting || '',
    showSources: !!b.show_sources, enabled: !!b.enabled, credentials: {}
  }
  editing.value = b
}
function toggleKb(id) {
  const arr = form.value.kbIds
  form.value.kbIds = arr.includes(id) ? arr.filter(x => x !== id) : [...arr, id]
}
async function save() {
  if (!form.value.name.trim()) return toast('请填写机器人名称', 'error')
  busy.value = true
  try {
    const payload = {
      name: form.value.name.trim(),
      kbIds: form.value.kbIds,
      rateLimit: Number(form.value.rateLimit) || 60,
      greeting: form.value.greeting,
      showSources: form.value.showSources,
      enabled: form.value.enabled,
      credentials: form.value.credentials
    }
    if (editing.value.__new) {
      payload.provider = form.value.provider
      await api.createImBot(payload)
      toast('机器人已创建，请复制回调地址到对应平台', 'success')
    } else {
      await api.updateImBot(editing.value.id, payload)
      toast('机器人配置已更新', 'success')
    }
    editing.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function toggleEnabled(b) {
  try {
    await api.updateImBot(b.id, { enabled: !b.enabled })
    toast(b.enabled ? '已停用' : '已启用', 'success')
    await load()
  } catch (e) { toast(e.message, 'error') }
}
async function remove() {
  if (!deleting.value) return
  try {
    await api.deleteImBot(deleting.value.id)
    bots.value = bots.value.filter(b => b.id !== deleting.value.id)
    deleting.value = null
    toast('机器人已删除', 'success')
  } catch (e) { toast(e.message, 'error') }
}
async function copyUrl(b) {
  try { await navigator.clipboard.writeText(fullWebhook(b)); toast('回调地址已复制', 'success') }
  catch { toast('复制失败，请手动选择复制', 'error') }
}
function openTest(b) {
  testing.value = b
  testQuery.value = ''
  testResult.value = null
}
async function runTest() {
  if (!testing.value || !testQuery.value.trim() || testBusy.value) return
  testBusy.value = true
  try {
    testResult.value = await api.testImBot(testing.value.id, testQuery.value.trim())
  } catch (e) { toast(e.message, 'error') }
  finally { testBusy.value = false }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="IM CHANNELS" title="钉钉与飞书机器人">
      <template #desc><p>将企业知识库接入飞书 / 钉钉群聊与单聊，员工无需打开网页即可随时提问，回答以卡片形式附带引用来源。</p></template>
      <template #actions>
        <button class="btn" @click="openCreate('dingtalk')"><Icon name="plus" :size="14" />接入钉钉</button>
        <button class="btn primary" @click="openCreate('feishu')"><Icon name="plus" :size="14" />接入飞书</button>
      </template>
    </PageHeader>

    <section class="card section-card">
      <div class="card-head">
        <div>
          <div class="eyebrow">BOTS</div>
          <h2>已接入机器人</h2>
          <div class="sub">所有凭证均使用 Fernet 加密存储；回调接口自动去重并限流，点击「模拟测试」可预览实际下发的卡片报文。</div>
        </div>
        <span class="count-pill">{{ bots.length }} 个机器人</span>
      </div>

      <div v-if="loading" style="padding:12px"><div v-for="i in 3" :key="i" class="skeleton" style="height:64px;margin-bottom:8px" /></div>
      <div v-else-if="!bots.length" class="empty-soft">
        <div class="big"><Icon name="chat" :size="26" /></div>
        还没有接入飞书或钉钉机器人，点击右上角即可创建并获取回调地址。
        <div class="form-hint" style="margin-top:8px">创建后可在机器人卡片上点击「模拟测试」，预览飞书 / 钉钉实际下发的卡片报文。</div>
      </div>
      <div v-else class="table-wrap">
        <table class="data-table" style="min-width:880px">
          <thead>
            <tr>
              <th>名称</th><th>平台</th><th>知识库范围</th><th>回调地址</th><th>限流</th><th>状态</th><th>最近调用</th><th style="text-align:right;width:170px">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in bots" :key="b.id">
              <td>
                <div style="font-weight:600">{{ b.name }}</div>
                <div class="form-hint" style="font-size:10.5px">{{ b.show_sources ? '附带引用来源' : '仅回答正文' }} · 累计 {{ b.use_count }} 次</div>
              </td>
              <td><span class="badge" :class="PROVIDERS[b.provider]?.badge || 'gray'">{{ PROVIDERS[b.provider]?.label || b.provider }}</span></td>
              <td style="max-width:170px;font-size:12px">{{ kbText(b) }}</td>
              <td style="max-width:260px">
                <div style="display:flex;align-items:center;gap:6px">
                  <code style="font-family:var(--mono);font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1">{{ b.webhook_path }}</code>
                  <button class="icon-btn" style="width:26px;height:26px" title="复制完整回调地址" @click="copyUrl(b)"><Icon name="copy" :size="12" /></button>
                </div>
              </td>
              <td style="font-size:12px">{{ b.rate_limit }}/分</td>
              <td><span class="badge" :class="b.enabled ? 'green' : 'gray'">{{ b.enabled ? '启用' : '停用' }}</span></td>
              <td style="font-size:11.5px;color:var(--muted);white-space:nowrap">{{ b.last_event_at ? fmtTime(b.last_event_at) : '从未' }}</td>
              <td>
                <div class="td-actions">
                  <button class="btn xs soft" @click="openTest(b)">模拟测试</button>
                  <button class="icon-btn" title="编辑" @click="openEdit(b)"><Icon name="edit" :size="13" /></button>
                  <button class="icon-btn" :title="b.enabled ? '停用' : '启用'" @click="toggleEnabled(b)"><Icon :name="b.enabled ? 'ban' : 'check'" :size="13" /></button>
                  <button class="icon-btn danger" title="删除" @click="deleting = b"><Icon name="trash" :size="13" /></button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <Modal v-if="editing" :title="editing.__new ? `接入${activeProviderMeta.label}机器人` : `编辑 · ${editing.name}`" width="600px" @close="!busy && (editing = null)">
      <div class="kb-form-section">
        <div class="kb-form-section-title">基础配置</div>
        <div class="form-row">
          <div class="field"><label>机器人名称</label><input v-model="form.name" class="input" placeholder="例如：人事制度助手" /></div>
          <div class="field"><label>平台</label>
            <select v-model="form.provider" class="select" :disabled="!editing.__new">
              <option value="feishu">飞书（Feishu）</option>
              <option value="dingtalk">钉钉（DingTalk）</option>
            </select>
          </div>
        </div>
        <div class="field"><label>绑定知识库范围（不选 = 全部公共库）</label>
          <div style="display:flex;gap:10px;flex-wrap:wrap;max-height:110px;overflow:auto">
            <label v-for="k in kbs" :key="k.id" class="check-line"><input type="checkbox" :checked="form.kbIds.includes(k.id)" @change="toggleKb(k.id)" /> {{ k.name }}</label>
          </div>
        </div>
        <div class="form-row">
          <div class="field"><label>限流（次/分钟）</label><input v-model.number="form.rateLimit" class="input" type="number" min="1" max="600" /></div>
          <div class="field"><label>回答选项</label>
            <label class="check-line"><input v-model="form.showSources" type="checkbox" /> 卡片末尾附带引用来源</label>
          </div>
        </div>
        <div class="field" style="margin-bottom:0"><label>欢迎 / 帮助文案（可选）</label>
          <textarea v-model="form.greeting" class="textarea" style="min-height:66px" placeholder="用户发送「帮助」或空白 @ 时回复的引导语" />
        </div>
      </div>

      <div class="kb-form-section">
        <div class="kb-form-section-title">{{ activeProviderMeta.label }}平台凭证（加密存储）</div>
        <div class="provider-tip" style="margin-bottom:12px">{{ activeProviderMeta.desc }}</div>
        <div class="cred-grid">
          <div v-for="f in activeProviderMeta.fields" :key="f.key" class="field" style="margin-bottom:10px">
            <label>{{ f.label }}</label>
            <input v-model="form.credentials[f.key]" :type="f.secret ? 'password' : 'text'" class="input"
                   :placeholder="editing.__new ? f.placeholder : (editing.credentials_masked?.[f.key] ? `已配置：${editing.credentials_masked[f.key]}（留空保持）` : f.placeholder)" />
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="save"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="testing" :title="`模拟测试 · ${testing.name}`" width="660px" @close="testing = null">
      <template #desc><p>直接调用该机器人绑定的知识库检索与回答链路，并预览下发到{{ PROVIDERS[testing.provider]?.label }}的卡片报文（不计入线上日志）。</p></template>
      <div style="display:flex;gap:8px;margin-bottom:14px">
        <input v-model="testQuery" class="input" placeholder="输入测试问题，例如：差旅住宿标准是多少？" @keyup.enter="runTest" />
        <button class="btn primary" :disabled="testBusy || !testQuery.trim()" @click="runTest"><span v-if="testBusy" class="spin" />发送</button>
      </div>
      <template v-if="testResult">
        <div class="form-hint" style="margin-bottom:8px">
          耗时 {{ testResult.latencyMs }} ms · 命中 {{ testResult.sources?.length || 0 }} 个来源 · 模式 {{ testResult.generator }}
        </div>
        <div class="qa-answer" style="margin-bottom:12px">{{ testResult.answer }}</div>
        <div class="eyebrow" style="margin-bottom:6px">{{ PROVIDERS[testing.provider]?.label }} 卡片 / Markdown 报文预览</div>
        <pre class="code-block">{{ JSON.stringify(testResult.payload, null, 2) }}</pre>
      </template>
      <template #footer>
        <button class="btn" @click="testing = null">关闭</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除机器人" width="420px" @close="deleting = null">
      <template #desc><p>删除「{{ deleting.name }}」后，平台回调地址将立即返回 404，不可恢复。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" @click="remove">确认删除</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.code-block { background: var(--code-bg); color: #e4e7ec; border: 1px solid var(--line); font-family: var(--mono); font-size: 11px; padding: 12px 14px; border-radius: 10px; overflow: auto; max-height: 260px; line-height: 1.6; margin: 0; }
</style>
