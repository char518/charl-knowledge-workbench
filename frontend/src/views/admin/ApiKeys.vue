<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api, API_BASE } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast } from '../../store.js'

const keys = ref([])
const kbs = ref([])
const loading = ref(true)
const editing = ref(null)   // { __new: true } | key
const form = ref(blankForm())
const busy = ref(false)
const deleting = ref(null)
const rotating = ref(null)
const secretShown = ref(null)   // { name, secret, rotated }
const SCOPE_LABEL = { retrieval: '检索', chat: '问答', read: '只读元数据' }

function blankForm() {
  return { name: '', scopes: ['retrieval', 'chat'], kbIds: [], rateLimit: 60, expiresDays: '' }
}
const kbName = id => kbs.value.find(k => k.id === id)?.name || id
const scopeText = k => (k.scopes || []).map(s => SCOPE_LABEL[s] || s).join(' / ')
const kbText = k => (k.kb_ids || []).length ? k.kb_ids.map(kbName).join('、') : '全部公共库'
const isExpired = k => k.expires_at && k.expires_at < new Date().toISOString()
const curlRetrieval = computed(() => `curl -X POST ${API_BASE || ''}/api/v1/retrieval \\
  -H "Authorization: Bearer rk-你的密钥" -H "Content-Type: application/json" \\
  -d '{"query": "一线城市住宿标准是多少？", "kbIds": []}'`)
const curlChat = computed(() => `curl -X POST ${API_BASE || ''}/api/v1/chat \\
  -H "Authorization: Bearer rk-你的密钥" -H "Content-Type: application/json" \\
  -d '{"message": "一线城市住宿标准是多少？"}'`)

onMounted(load)
async function load() {
  loading.value = true
  try {
    const [k, b] = await Promise.all([api.apiKeys(), api.kbs()])
    keys.value = k.keys || []
    kbs.value = b.knowledgeBases || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
function openCreate() { form.value = blankForm(); editing.value = { __new: true } }
function openEdit(k) {
  form.value = { name: k.name, scopes: [...(k.scopes || [])], kbIds: [...(k.kb_ids || [])], rateLimit: k.rate_limit, expiresDays: '' }
  editing.value = k
}
function toggleScope(s) {
  const arr = form.value.scopes
  form.value.scopes = arr.includes(s) ? arr.filter(x => x !== s) : [...arr, s]
}
function toggleKb(id) {
  const arr = form.value.kbIds
  form.value.kbIds = arr.includes(id) ? arr.filter(x => x !== id) : [...arr, id]
}
async function save() {
  if (!form.value.name.trim()) return toast('请填写名称', 'error')
  if (!form.value.scopes.length) return toast('至少选择一个权限', 'error')
  busy.value = true
  try {
    const payload = {
      name: form.value.name.trim(), scopes: form.value.scopes, kbIds: form.value.kbIds,
      rateLimit: Number(form.value.rateLimit) || 60,
      ...(form.value.expiresDays ? { expiresDays: Number(form.value.expiresDays) } : {})
    }
    if (editing.value.__new) {
      const data = await api.createApiKey(payload)
      secretShown.value = { name: data.key.name, secret: data.secret, rotated: false }
    } else {
      await api.updateApiKey(editing.value.id, payload)
      toast('API Key 已更新', 'success')
    }
    editing.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function confirmRotate() {
  const k = rotating.value
  if (!k) return
  try {
    const data = await api.rotateApiKey(k.id)
    rotating.value = null
    secretShown.value = { name: k.name, secret: data.secret, rotated: true }
    await load()
  } catch (e) { toast(e.message, 'error') }
}
async function toggleEnabled(k) {
  try {
    await api.updateApiKey(k.id, { enabled: !k.enabled })
    toast(k.enabled ? '已停用' : '已启用', 'success')
    await load()
  } catch (e) { toast(e.message, 'error') }
}
async function remove() {
  if (!deleting.value) return
  try {
    await api.deleteApiKey(deleting.value.id)
    keys.value = keys.value.filter(k => k.id !== deleting.value.id)
    deleting.value = null
    toast('API Key 已删除', 'success')
  } catch (e) { toast(e.message, 'error') }
}
async function copySecret() {
  try { await navigator.clipboard.writeText(secretShown.value.secret); toast('密钥已复制', 'success') }
  catch { toast('复制失败，请手动选择复制', 'error') }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="OPEN PLATFORM" title="开放 API · API Key">
      <template #desc><p>让 OA / 工单 / 钉钉 / 飞书等业务系统通过 API Key 调用知识库检索与问答。密钥哈希存储，明文仅在创建或轮换时显示一次。</p></template>
      <template #actions>
        <a class="btn" :href="(API_BASE || '') + '/docs'" target="_blank" rel="noopener"><Icon name="external" :size="14" />OpenAPI 文档</a>
        <button class="btn primary" @click="openCreate"><Icon name="plus" :size="14" />新建 Key</button>
      </template>
    </PageHeader>

    <section class="card section-card">
      <div class="section-head"><h3>密钥列表（{{ keys.length }}）</h3></div>
      <div v-if="loading" style="padding:12px"><div v-for="i in 3" :key="i" class="skeleton" style="height:48px;margin-bottom:8px" /></div>
      <div v-else class="table-wrap">
        <table class="data-table" style="min-width:860px">
          <thead><tr><th>名称</th><th>密钥</th><th>权限</th><th>知识库范围</th><th>限流</th><th>状态</th><th>最近使用</th><th>调用</th><th style="width:130px">操作</th></tr></thead>
          <tbody>
            <tr v-for="k in keys" :key="k.id">
              <td style="font-weight:550">{{ k.name }}</td>
              <td style="font-family:var(--mono);font-size:11px">{{ k.masked }}</td>
              <td><span v-for="s in k.scopes" :key="s" class="badge blue" style="font-size:9px;padding:1px 5px;margin-right:3px">{{ SCOPE_LABEL[s] || s }}</span></td>
              <td style="max-width:180px;font-size:11.5px">{{ kbText(k) }}</td>
              <td style="font-size:11.5px">{{ k.rate_limit }}/分</td>
              <td>
                <span v-if="!k.enabled" class="badge gray">停用</span>
                <span v-else-if="isExpired(k)" class="badge red">已过期</span>
                <span v-else class="badge green">启用</span>
              </td>
              <td style="font-size:11px;color:var(--muted)">{{ k.last_used_at ? fmtTime(k.last_used_at) : '从未' }}</td>
              <td>{{ k.use_count }}</td>
              <td>
                <button class="icon-btn" title="编辑" @click="openEdit(k)"><Icon name="edit" :size="13" /></button>
                <button class="icon-btn" title="轮换密钥" @click="rotating = k"><Icon name="refresh" :size="13" /></button>
                <button class="icon-btn" :title="k.enabled ? '停用' : '启用'" @click="toggleEnabled(k)"><Icon :name="k.enabled ? 'ban' : 'check'" :size="13" /></button>
                <button class="icon-btn danger" title="删除" @click="deleting = k"><Icon name="trash" :size="13" /></button>
              </td>
            </tr>
            <tr v-if="!keys.length"><td colspan="9"><div class="empty-row">还没有 API Key：新建后即可用 Bearer 方式调用 /api/v1/* 接口</div></td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="card section-card">
      <div class="section-head"><h3>集成示例</h3></div>
      <div class="form-hint" style="margin-bottom:8px">鉴权：<code>Authorization: Bearer rk-…</code>（或 <code>X-API-Key</code>）。scope：retrieval=检索，chat=同步问答，read=元数据。空知识库范围=全部公共库；显式列表=精确授权（可含受限库）。完整接口见 OpenAPI 文档。</div>
      <div class="eyebrow" style="margin:8px 0 4px">检索</div>
      <pre class="code-block">{{ curlRetrieval }}</pre>
      <div class="eyebrow" style="margin:10px 0 4px">问答（同步返回答案 + 来源 + 置信度）</div>
      <pre class="code-block">{{ curlChat }}</pre>
    </section>

    <Modal v-if="editing" :title="editing.__new ? '新建 API Key' : '编辑 API Key'" width="560px" @close="!busy && (editing = null)">
      <div class="field"><label>名称（用途标识）</label><input v-model="form.name" class="input" placeholder="例如：OA 工单系统" /></div>
      <div class="field"><label>权限 scope</label>
        <div style="display:flex;gap:14px;flex-wrap:wrap">
          <label v-for="(label, s) in SCOPE_LABEL" :key="s" class="check-line"><input type="checkbox" :checked="form.scopes.includes(s)" @change="toggleScope(s)" /> {{ label }}（{{ s }}）</label>
        </div>
      </div>
      <div class="field"><label>知识库范围（不选 = 全部公共库）</label>
        <div style="display:flex;gap:10px;flex-wrap:wrap;max-height:120px;overflow:auto">
          <label v-for="k in kbs" :key="k.id" class="check-line"><input type="checkbox" :checked="form.kbIds.includes(k.id)" @change="toggleKb(k.id)" /> {{ k.name }}</label>
        </div>
      </div>
      <div class="form-row">
        <div class="field"><label>限流（次/分钟，1~600）</label><input v-model.number="form.rateLimit" class="input" type="number" min="1" max="600" /></div>
        <div class="field"><label>有效期（天，留空永久）</label><input v-model="form.expiresDays" class="input" type="number" min="1" max="3650" placeholder="永久" /></div>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="save"><span v-if="busy" class="spin" />{{ editing.__new ? '创建' : '保存' }}</button>
      </template>
    </Modal>

    <Modal v-if="secretShown" :title="secretShown.rotated ? '密钥已轮换' : '密钥已创建'" width="560px" @close="secretShown = null">
      <template #desc><p>「{{ secretShown.name }}」的完整密钥<strong>仅显示这一次</strong>，请立即复制保存到调用方系统；服务端只存哈希，无法再次查看。</p></template>
      <div class="secret-box">{{ secretShown.secret }}</div>
      <template #footer>
        <button class="btn" @click="secretShown = null">我已保存</button>
        <button class="btn primary" @click="copySecret"><Icon name="copy" :size="13" />复制密钥</button>
      </template>
    </Modal>

    <Modal v-if="rotating" title="轮换 API Key" width="440px" @close="rotating = null">
      <template #desc><p>确定轮换「{{ rotating.name }}」的密钥？旧密钥将<strong>立即失效</strong>，请及时更新调用方配置。</p></template>
      <template #footer>
        <button class="btn" @click="rotating = null">取消</button>
        <button class="btn primary" @click="confirmRotate">确认轮换</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除 API Key" width="420px" @close="deleting = null">
      <template #desc><p>删除「{{ deleting.name }}」后，使用该密钥的调用方将立即收到 401，不可恢复。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" @click="remove">确认删除</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.code-block { background: var(--code-bg); color: #e2e8f0; border: 1px solid var(--line); font-family: var(--mono); font-size: 11.5px; padding: 12px 14px; border-radius: 10px; overflow-x: auto; line-height: 1.7; margin: 0; }
.secret-box { font-family: var(--mono); font-size: 14px; background: var(--green-soft); border: 1px solid var(--green-border); color: var(--green-ink); padding: 14px; border-radius: 10px; word-break: break-all; user-select: all; }
</style>
