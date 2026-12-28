<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { toast, refreshStats } from '../../store.js'

const SECTION_LABEL = { llm: 'LLM ', embedding: 'Embedding ', reranker: 'Reranker ', all: '全部' }

const loading = ref(true)
const saving = ref('')
const testing = reactive({ llm: false, embedding: false, reranker: false })
const testResults = reactive({ llm: null, embedding: null, reranker: null })
const settings = ref(null)
const runtime = ref(null)
const savedAt = ref('')
const rebuild = ref({ running: false, stage: 'idle', progress: 0, total: 0, error: '' })
const baseline = ref({ llm: '', embedding: '', reranker: '' })

const form = reactive({
  llm: {
    enabled_mode: 'auto', base_url: '', model: '', api_key: '', clear_api_key: false,
    temperature: 0.2, timeout: 90, context_chars: 24000, allow_sensitive_external: false
  },
  embedding: { provider: 'auto', base_url: '', model: '', api_key: '', clear_api_key: false },
  reranker: { provider: 'none', base_url: '', model: '', api_key: '', clear_api_key: false, top_n: 30 }
})

let pollTimer = null

const llmActive = computed(() => runtime.value?.llmMode === 'llm')
const rebuildRunning = computed(() => !!rebuild.value?.running)
const rebuildFailed = computed(() => !rebuildRunning.value && !!rebuild.value?.error)

const llmKeyAvailable = computed(() => {
  if ((form.llm.api_key || '').trim()) return true
  if (form.llm.clear_api_key) return false
  return !!settings.value?.llm?.api_key_configured
})

const llmModeHint = computed(() => {
  const mode = form.llm.enabled_mode
  if (mode === 'off') return { warn: false, text: '已关闭：回答使用本地检索抽取，不调用大模型。' }
  if (mode === 'on') return { warn: false, text: '强制启用：即使未填写 API Key 也会调用 LLM（适合本地 Ollama / vLLM 等免密钥模型）。' }
  if (llmKeyAvailable.value) return { warn: false, text: '自动模式：已检测到 API Key，保存后自动启用 LLM。' }
  return { warn: true, text: '自动模式：未检测到 API Key，保存后不会启用 LLM。使用本地 / 免密钥模型请选择「强制启用」。' }
})

const dirty = computed(() => ({
  llm: sectionSnapshot('llm') !== baseline.value.llm,
  embedding: sectionSnapshot('embedding') !== baseline.value.embedding,
  reranker: sectionSnapshot('reranker') !== baseline.value.reranker
}))
const anyDirty = computed(() => dirty.value.llm || dirty.value.embedding || dirty.value.reranker)

function llmPayload() {
  return {
    enabled_mode: form.llm.enabled_mode,
    base_url: (form.llm.base_url || '').trim(),
    model: (form.llm.model || '').trim(),
    api_key: (form.llm.api_key || '').trim(),
    clear_api_key: !!form.llm.clear_api_key,
    temperature: Number(form.llm.temperature),
    timeout: Number(form.llm.timeout),
    context_chars: Number(form.llm.context_chars),
    allow_sensitive_external: !!form.llm.allow_sensitive_external
  }
}

function embeddingPayload() {
  return {
    provider: form.embedding.provider,
    base_url: (form.embedding.base_url || '').trim(),
    model: (form.embedding.model || '').trim(),
    api_key: (form.embedding.api_key || '').trim(),
    clear_api_key: !!form.embedding.clear_api_key
  }
}

function rerankerPayload() {
  return {
    provider: form.reranker.provider,
    base_url: (form.reranker.base_url || '').trim(),
    model: (form.reranker.model || '').trim(),
    api_key: (form.reranker.api_key || '').trim(),
    clear_api_key: !!form.reranker.clear_api_key,
    top_n: Number(form.reranker.top_n)
  }
}

function payloadFor(target) {
  if (target === 'llm') return llmPayload()
  if (target === 'embedding') return embeddingPayload()
  return rerankerPayload()
}

function sectionSnapshot(target) {
  return JSON.stringify(payloadFor(target))
}

function syncSectionForm(target, s = settings.value) {
  if (!s) return
  if (target === 'llm') {
    const llm = s.llm || {}
    Object.assign(form.llm, {
      enabled_mode: llm.enabled_mode || 'auto',
      base_url: llm.base_url || '',
      model: llm.model || '',
      api_key: '',
      clear_api_key: false,
      temperature: llm.temperature ?? 0.2,
      timeout: llm.timeout ?? 90,
      context_chars: llm.context_chars ?? 24000,
      allow_sensitive_external: !!llm.allow_sensitive_external
    })
  } else if (target === 'embedding') {
    const emb = s.embedding || {}
    Object.assign(form.embedding, {
      provider: emb.provider || 'auto',
      base_url: emb.base_url || '',
      model: emb.model || '',
      api_key: '',
      clear_api_key: false
    })
  } else if (target === 'reranker') {
    const rer = s.reranker || {}
    Object.assign(form.reranker, {
      provider: rer.provider || 'none',
      base_url: rer.base_url || '',
      model: rer.model || '',
      api_key: '',
      clear_api_key: false,
      top_n: rer.top_n ?? 30
    })
  }
  baseline.value[target] = sectionSnapshot(target)
}

function syncForm() {
  for (const t of ['llm', 'embedding', 'reranker']) syncSectionForm(t)
}

function applyState(data, { sync = false } = {}) {
  if (!data) return
  if (data.settings) settings.value = data.settings
  if (data.runtime) runtime.value = data.runtime
  if (data.rebuild) rebuild.value = data.rebuild
  if (data.savedAt !== undefined) savedAt.value = data.savedAt || ''
  if (sync) syncForm()
}

async function load() {
  loading.value = true
  try {
    const data = await api.modelConfig()
    applyState(data, { sync: true })
    Object.assign(testResults, { llm: null, embedding: null, reranker: null })
    if (data.rebuild?.running) startPolling()
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    loading.value = false
  }
}

function revert() {
  syncForm()
  Object.assign(testResults, { llm: null, embedding: null, reranker: null })
  toast('已放弃未保存的修改', 'success')
}

async function save(target = 'all') {
  if (saving.value) return
  if (target === 'all' || target === 'llm') {
    const temperature = Number(form.llm.temperature)
    if (!Number.isFinite(temperature) || temperature < 0 || temperature > 2) {
      return toast('温度需要在 0 - 2 之间', 'error')
    }
  }
  saving.value = target
  try {
    const payload = target === 'all'
      ? { llm: llmPayload(), embedding: embeddingPayload(), reranker: rerankerPayload() }
      : { [target]: payloadFor(target) }
    const data = await api.saveModelConfig(payload)
    if (data.settings) settings.value = data.settings
    if (data.runtime) runtime.value = data.runtime
    if (data.rebuild) rebuild.value = data.rebuild
    if (data.savedAt) savedAt.value = data.savedAt
    if (target === 'all') syncForm()
    else syncSectionForm(target)
    refreshStats(true)
    if (data.embeddingRebuildStarted || data.rebuild?.running) {
      toast('配置已保存，正在后台重建向量索引', 'success')
      startPolling()
    } else {
      toast(`${SECTION_LABEL[target] || ''}配置已保存并立即生效`, 'success')
    }
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    saving.value = ''
  }
}

async function test(target) {
  if (testing[target]) return
  testing[target] = true
  testResults[target] = null
  try {
    const result = await api.testModelConfig(target, payloadFor(target))
    testResults[target] = result
    if (result.ok) {
      if (target === 'llm' && form.llm.enabled_mode === 'auto' && !llmKeyAvailable.value) {
        form.llm.enabled_mode = 'on'
        toast('连接测试成功：未填写 API Key，已自动切换为「强制启用」，请保存配置后生效', 'success')
      } else {
        toast('连接测试成功，点击「保存配置」后才会生效', 'success')
      }
    } else {
      toast(result.error || '连接测试失败', 'error')
    }
  } catch (e) {
    testResults[target] = { ok: false, error: e.message }
    toast(e.message, 'error')
  } finally {
    testing[target] = false
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    try {
      const data = await api.modelConfig()
      if (data.settings) settings.value = data.settings
      if (data.runtime) runtime.value = data.runtime
      if (data.rebuild) rebuild.value = data.rebuild
      if (data.savedAt !== undefined) savedAt.value = data.savedAt || ''
      if (!data.rebuild?.running) {
        stopPolling()
        if (data.rebuild?.error) toast(`向量重建失败：${data.rebuild.error}`, 'error')
        else toast('向量索引重建完成', 'success')
        refreshStats(true)
      }
    } catch (e) {
      // 轮询失败时静默重试；避免打断后台重建
    }
  }, 1500)
}

function testSummary(target) {
  const r = testResults[target]
  if (!r) return ''
  if (!r.ok) return r.error || '连接失败'
  const parts = []
  if (r.latencyMs) parts.push(`${r.latencyMs} ms`)
  if (r.message) parts.push(r.message)
  if (r.dim) parts.push(`${r.dim} 维`)
  if (r.sample) parts.push(`返回：${r.sample}`)
  return parts.join(' · ') || '连接正常'
}

function handleBeforeUnload(e) {
  if (!anyDirty.value || saving.value) return
  e.preventDefault()
  e.returnValue = ''
}

const leaveModal = ref(false)
let leaveResolve = null

function confirmLeave(ok) {
  leaveModal.value = false
  if (leaveResolve) {
    leaveResolve(ok)
    leaveResolve = null
  }
}

onBeforeRouteLeave(() => {
  if (saving.value || !anyDirty.value) return true
  leaveModal.value = true
  return new Promise(resolve => { leaveResolve = resolve })
})

onMounted(() => {
  window.addEventListener('beforeunload', handleBeforeUnload)
  load()
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', handleBeforeUnload)
  stopPolling()
})
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="MODEL RUNTIME" title="模型配置">
      <template #actions>
        <button class="btn" :disabled="loading || !!saving" @click="load"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn primary" :disabled="loading || !!saving" @click="save('all')">
          <span v-if="saving === 'all'" class="spin" /><Icon v-else name="check" :size="15" />保存全部配置
        </button>
      </template>
    </PageHeader>

    <div v-if="anyDirty" class="mc-unsaved-bar">
      <span class="mc-unsaved-text"><Icon name="alert" :size="14" />有未保存的配置变更，保存后才会生效</span>
      <div class="mc-unsaved-actions">
        <button class="btn sm" :disabled="!!saving" @click="revert">放弃更改</button>
        <button class="btn sm primary" :disabled="!!saving" @click="save('all')">
          <span v-if="saving === 'all'" class="spin" /><Icon v-else name="check" :size="13" />保存全部配置
        </button>
      </div>
    </div>

    <section class="card section-card">
      <div class="card-head">
        <div>
          <div class="eyebrow">RUNTIME STATUS</div>
          <h2>当前运行模式</h2>
          <div class="sub">保存后立即生效，无需重启服务；员工问答页会同步显示当前回答模式。</div>
        </div>
        <span class="badge" :class="llmActive ? 'green' : 'amber'">{{ llmActive ? 'LLM 模式' : '本地检索模式' }}</span>
      </div>
      <div class="mc-status-grid">
        <div class="mc-status-item">
          <div class="mc-status-label">回答生成</div>
          <div class="mc-status-value">{{ llmActive ? `LLM · ${runtime?.llmModel || '已配置'}` : '本地抽取式回答' }}</div>
          <div class="mc-status-sub">{{ llmActive ? '由大模型基于检索证据生成回答' : '未启用大模型，当前由检索片段抽取拼接回答' }}</div>
        </div>
        <div class="mc-status-item">
          <div class="mc-status-label">向量模型</div>
          <div class="mc-status-value">
            {{ runtime?.embeddingProvider || '—' }} · {{ runtime?.embeddingModel || '—' }}
            <span v-if="runtime?.embeddingDim"> · {{ runtime.embeddingDim }} 维</span>
          </div>
          <div class="mc-status-sub" :class="{ 'mc-warn-text': runtime?.embeddingDegraded }">
            {{ runtime?.embeddingDegraded ? '向量服务异常，当前降级为本地哈希向量' : '用于 Milvus 语义召回' }}
          </div>
        </div>
        <div class="mc-status-item">
          <div class="mc-status-label">重排模型</div>
          <div class="mc-status-value">{{ !runtime || runtime.rerankerProvider === 'none' ? '未启用' : runtime.rerankerProvider }}</div>
          <div class="mc-status-sub">混合检索后对候选片段做精排</div>
        </div>
      </div>
      <div v-if="savedAt" class="mc-saved-at"><Icon name="clock" :size="12" />上次保存：{{ fmtTime(savedAt) }}</div>
    </section>

    <section v-if="rebuildRunning || rebuildFailed" class="card mc-rebuild" :class="{ err: rebuildFailed }">
      <div class="mc-rebuild-top">
        <div class="mc-rebuild-title">
          <span v-if="rebuildRunning" class="spin" /><Icon v-else name="alert" :size="15" />
          {{ rebuildRunning ? '正在重建向量索引' : '向量索引重建失败' }}
        </div>
        <span class="badge" :class="rebuildRunning ? 'blue' : 'red'">{{ rebuild.progress || 0 }}%</span>
      </div>
      <div v-if="rebuildRunning" class="mc-progress"><i :style="{ width: Math.max(2, rebuild.progress || 0) + '%' }" /></div>
      <div class="form-hint">
        {{ rebuildRunning ? `${rebuild.stage || '处理中'}${rebuild.total ? ` · 共 ${rebuild.total} 个片段` : ''}` : rebuild.error }}
      </div>
    </section>

    <section class="card section-card">
      <div class="card-head">
        <div>
          <div class="eyebrow">GENERATION</div>
          <h2>LLM 对话模型</h2>
          <div class="sub">支持 OpenAI 兼容接口（OpenAI / DeepSeek / 通义 / Ollama / vLLM 等）。</div>
        </div>
        <div class="mc-head-badges">
          <span v-if="dirty.llm" class="badge amber">未保存</span>
          <span class="badge" :class="llmActive ? 'green' : 'amber'">{{ llmActive ? '已启用' : '未启用' }}</span>
        </div>
      </div>

      <div class="mc-grid">
        <div class="field">
          <label>启用模式</label>
          <select v-model="form.llm.enabled_mode" class="select">
            <option value="auto">自动（配置 API Key 后启用）</option>
            <option value="on">强制启用（本地 / 免密钥模型）</option>
            <option value="off">关闭（使用本地检索回答）</option>
          </select>
          <div class="form-hint" :class="{ 'mc-warn-text': llmModeHint.warn }">{{ llmModeHint.text }}</div>
        </div>
        <div class="field">
          <label>模型名称</label>
          <input v-model="form.llm.model" class="input" placeholder="gpt-4o-mini / deepseek-chat / qwen-plus" />
        </div>
      </div>

      <div class="field">
        <label>Base URL</label>
        <input v-model="form.llm.base_url" class="input mono" placeholder="https://api.openai.com/v1" />
      </div>

      <div class="field">
        <label>
          API Key
          <span v-if="settings?.llm?.api_key_configured" class="badge green" style="margin-left:6px">已配置 {{ settings.llm.api_key_masked }}</span>
        </label>
        <input v-model="form.llm.api_key" type="password" autocomplete="new-password" class="input"
               :disabled="form.llm.clear_api_key"
               :placeholder="settings?.llm?.api_key_configured ? '留空保持已保存的密钥不变' : '粘贴 API Key（本地模型可留空）'" />
        <label v-if="settings?.llm?.api_key_configured" class="check-line" style="margin:2px 0 0">
          <input v-model="form.llm.clear_api_key" type="checkbox" /> 清除已保存的 API Key
        </label>
        <div class="form-hint">密钥加密保存在服务端，接口只返回掩码，不会明文回显。</div>
      </div>

      <div class="mc-grid three">
        <div class="field">
          <label>温度（temperature）</label>
          <input v-model.number="form.llm.temperature" class="input" type="number" step="0.1" min="0" max="2" />
        </div>
        <div class="field">
          <label>超时（秒）</label>
          <input v-model.number="form.llm.timeout" class="input" type="number" min="5" max="600" />
        </div>
        <div class="field">
          <label>上下文预算（字符）</label>
          <input v-model.number="form.llm.context_chars" class="input" type="number" min="2000" step="1000" />
        </div>
      </div>

      <div class="field" style="margin-bottom:0">
        <label>密级数据保护</label>
        <label class="check-line" style="margin:0">
          <input v-model="form.llm.allow_sensitive_external" type="checkbox" /> 允许向外部 LLM 发送 L3 / L4 知识库的命中片段
        </label>
        <div class="form-hint">默认关闭。关闭后命中高密级知识库的问题会改用本地抽取式回答，避免数据外发。</div>
      </div>

      <div class="mc-card-foot">
        <button class="btn" :disabled="testing.llm" @click="test('llm')">
          <span v-if="testing.llm" class="spin" /><Icon v-else name="zap" :size="14" />测试连接
        </button>
        <button class="btn" :class="{ primary: dirty.llm }" :disabled="!!saving" @click="save('llm')">
          <span v-if="saving === 'llm'" class="spin" /><Icon v-else name="check" :size="14" />保存 LLM 配置
        </button>
        <span class="form-hint">测试不会保存配置，修改后需点击保存。</span>
        <div v-if="testResults.llm" class="mc-test" :class="testResults.llm.ok ? 'ok' : 'err'">
          <Icon :name="testResults.llm.ok ? 'check' : 'alert'" :size="13" />
          <span>
            {{ testResults.llm.ok ? `连接成功 · ${testSummary('llm')}` : `连接失败：${testSummary('llm')}` }}
            <b v-if="testResults.llm.ok && dirty.llm" class="mc-test-unsaved">尚未保存，请点击「保存 LLM 配置」</b>
          </span>
        </div>
      </div>
    </section>

    <section class="card section-card">
      <div class="card-head">
        <div>
          <div class="eyebrow">EMBEDDING</div>
          <h2>Embedding 向量模型</h2>
          <div class="sub">用于 Milvus 语义召回。修改配置后会自动重新向量化全部 Chunk 并重建索引。</div>
        </div>
        <div class="mc-head-badges">
          <span v-if="dirty.embedding" class="badge amber">未保存</span>
          <span class="badge" :class="runtime?.embeddingDegraded ? 'red' : (runtime?.embeddingProvider === 'hash' ? 'gray' : 'blue')">
            {{ runtime?.embeddingDegraded ? '降级中' : `当前：${runtime?.embeddingProvider || '—'}` }}
          </span>
        </div>
      </div>

      <div class="mc-note">
        <Icon name="alert" :size="14" />
        <span>保存 Embedding 配置（服务商 / 地址 / 模型 / 密钥）会触发后台全量重新向量化与向量索引重建，重建期间检索可能降级。</span>
      </div>

      <div class="mc-grid">
        <div class="field">
          <label>向量服务商</label>
          <select v-model="form.embedding.provider" class="select">
            <option value="auto">自动（有 API Key 用远程，否则本地哈希）</option>
            <option value="openai">OpenAI 兼容接口</option>
            <option value="hash">本地哈希向量（离线可用）</option>
          </select>
        </div>
        <div class="field">
          <label>模型名称</label>
          <input v-model="form.embedding.model" class="input" placeholder="text-embedding-3-small / bge-m3" />
        </div>
      </div>

      <div class="field">
        <label>Base URL</label>
        <input v-model="form.embedding.base_url" class="input mono" placeholder="留空则复用 LLM 的 Base URL" />
      </div>

      <div class="field" style="margin-bottom:16px">
        <label>
          API Key
          <span v-if="settings?.embedding?.api_key_configured" class="badge green" style="margin-left:6px">已配置 {{ settings.embedding.api_key_masked }}</span>
        </label>
        <input v-model="form.embedding.api_key" type="password" autocomplete="new-password" class="input"
               :disabled="form.embedding.clear_api_key"
               :placeholder="settings?.embedding?.api_key_configured ? '留空保持已保存的密钥不变' : '粘贴 API Key'" />
        <label v-if="settings?.embedding?.api_key_configured" class="check-line" style="margin:2px 0 0">
          <input v-model="form.embedding.clear_api_key" type="checkbox" /> 清除已保存的 API Key
        </label>
      </div>

      <div class="mc-active-line">
        <span class="mc-status-label">当前生效</span>
        <span class="mono">{{ runtime?.embeddingProvider || '—' }}</span>
        <span>·</span><span>{{ runtime?.embeddingModel || '—' }}</span>
        <span v-if="runtime?.embeddingDim">· {{ runtime.embeddingDim }} 维</span>
        <span v-if="runtime?.embeddingDegraded" class="badge red">降级中</span>
      </div>

      <div class="mc-card-foot">
        <button class="btn" :disabled="testing.embedding" @click="test('embedding')">
          <span v-if="testing.embedding" class="spin" /><Icon v-else name="zap" :size="14" />测试连接
        </button>
        <button class="btn" :class="{ primary: dirty.embedding }" :disabled="!!saving" @click="save('embedding')">
          <span v-if="saving === 'embedding'" class="spin" /><Icon v-else name="check" :size="14" />保存 Embedding 配置
        </button>
        <span class="form-hint">测试不会保存配置，修改后需点击保存。</span>
        <div v-if="testResults.embedding" class="mc-test" :class="testResults.embedding.ok ? 'ok' : 'err'">
          <Icon :name="testResults.embedding.ok ? 'check' : 'alert'" :size="13" />
          <span>
            {{ testResults.embedding.ok ? `连接成功 · ${testSummary('embedding')}` : `连接失败：${testSummary('embedding')}` }}
            <b v-if="testResults.embedding.ok && dirty.embedding" class="mc-test-unsaved">尚未保存，请点击「保存 Embedding 配置」</b>
          </span>
        </div>
      </div>
    </section>

    <section class="card section-card">
      <div class="card-head">
        <div>
          <div class="eyebrow">RERANK</div>
          <h2>Reranker 重排模型</h2>
          <div class="sub">可选。启用后在 BM25 + 向量 RRF 融合结果上做二次精排。</div>
        </div>
        <div class="mc-head-badges">
          <span v-if="dirty.reranker" class="badge amber">未保存</span>
          <span class="badge" :class="!runtime || runtime.rerankerProvider === 'none' ? 'gray' : 'blue'">
            {{ !runtime || runtime.rerankerProvider === 'none' ? '未启用' : runtime.rerankerProvider }}
          </span>
        </div>
      </div>

      <div class="mc-grid">
        <div class="field">
          <label>重排服务商</label>
          <select v-model="form.reranker.provider" class="select">
            <option value="none">不启用</option>
            <option value="openai_compatible">OpenAI 兼容 /rerank 接口</option>
            <option value="jina">Jina Rerank</option>
          </select>
        </div>
        <div class="field">
          <label>模型名称</label>
          <input v-model="form.reranker.model" class="input" placeholder="BAAI/bge-reranker-v2-m3" />
        </div>
      </div>

      <div class="mc-grid">
        <div class="field">
          <label>Base URL</label>
          <input v-model="form.reranker.base_url" class="input mono" placeholder="留空则复用 LLM 的 Base URL" />
        </div>
        <div class="field">
          <label>精排候选数（top N）</label>
          <input v-model.number="form.reranker.top_n" class="input" type="number" min="1" max="100" />
        </div>
      </div>

      <div class="field" style="margin-bottom:0">
        <label>
          API Key
          <span v-if="settings?.reranker?.api_key_configured" class="badge green" style="margin-left:6px">已配置 {{ settings.reranker.api_key_masked }}</span>
        </label>
        <input v-model="form.reranker.api_key" type="password" autocomplete="new-password" class="input"
               :disabled="form.reranker.clear_api_key"
               :placeholder="settings?.reranker?.api_key_configured ? '留空保持已保存的密钥不变' : '粘贴 API Key'" />
        <label v-if="settings?.reranker?.api_key_configured" class="check-line" style="margin:2px 0 0">
          <input v-model="form.reranker.clear_api_key" type="checkbox" /> 清除已保存的 API Key
        </label>
      </div>

      <div class="mc-card-foot">
        <button class="btn" :disabled="testing.reranker" @click="test('reranker')">
          <span v-if="testing.reranker" class="spin" /><Icon v-else name="zap" :size="14" />测试连接
        </button>
        <button class="btn" :class="{ primary: dirty.reranker }" :disabled="!!saving" @click="save('reranker')">
          <span v-if="saving === 'reranker'" class="spin" /><Icon v-else name="check" :size="14" />保存 Reranker 配置
        </button>
        <span class="form-hint">测试不会保存配置，修改后需点击保存。</span>
        <div v-if="testResults.reranker" class="mc-test" :class="testResults.reranker.ok ? 'ok' : 'err'">
          <Icon :name="testResults.reranker.ok ? 'check' : 'alert'" :size="13" />
          <span>
            {{ testResults.reranker.ok ? `连接成功 · ${testSummary('reranker')}` : `连接失败：${testSummary('reranker')}` }}
            <b v-if="testResults.reranker.ok && dirty.reranker" class="mc-test-unsaved">尚未保存，请点击「保存 Reranker 配置」</b>
          </span>
        </div>
      </div>
    </section>

    <Modal v-if="leaveModal" title="有未保存的模型配置" width="440px" @close="confirmLeave(false)">
      <p style="margin:0;color:var(--muted);line-height:1.6">当前页面的模型配置存在未保存的修改，离开后这些改动将会丢失。确定要离开吗？</p>
      <template #footer>
        <button class="btn" @click="confirmLeave(false)">留在本页</button>
        <button class="btn danger" @click="confirmLeave(true)">放弃修改并离开</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.mc-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
.mc-grid.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.mc-grid .field { margin-bottom: 0; }
.mc-head-badges { display: flex; align-items: center; gap: 6px; flex: none; }
.mc-unsaved-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 12px 16px; border-radius: 12px; background: var(--amber-soft); border: 1px solid var(--amber-border); }
.mc-unsaved-text { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; font-weight: 600; color: var(--amber-ink); }
.mc-unsaved-actions { display: flex; align-items: center; gap: 8px; }
.mc-status-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.mc-status-item { background: var(--bg-2); border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; min-width: 0; }
.mc-status-label { font-size: 10.5px; letter-spacing: .8px; text-transform: uppercase; color: var(--muted-2); font-weight: 700; }
.mc-status-value { margin-top: 6px; font-size: 13px; font-weight: 650; color: var(--ink); word-break: break-all; }
.mc-status-sub { margin-top: 4px; font-size: 11px; color: var(--muted-2); line-height: 1.55; }
.mc-warn-text { color: var(--amber-ink); }
.mc-saved-at { display: inline-flex; align-items: center; gap: 6px; margin-top: 12px; font-size: 11px; color: var(--muted-2); }
.mc-rebuild { padding: 16px 20px; border: 1px solid var(--blue-border); background: var(--blue-soft); }
.mc-rebuild.err { border-color: var(--red-border); background: var(--red-soft); }
.mc-rebuild-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.mc-rebuild-title { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 650; color: var(--ink); }
.mc-progress { height: 6px; border-radius: 99px; background: var(--surface-3); overflow: hidden; margin: 12px 0 8px; }
.mc-progress i { display: block; height: 100%; border-radius: 99px; background: linear-gradient(90deg, var(--blue-2), var(--blue)); transition: width .35s; }
.mc-note { display: flex; align-items: flex-start; gap: 8px; padding: 10px 12px; border-radius: 10px; background: var(--amber-soft); border: 1px solid var(--amber-border); font-size: 11.5px; color: var(--amber-ink); line-height: 1.6; margin-bottom: 16px; }
.mc-note svg { flex: none; margin-top: 2px; }
.mc-active-line { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 11.5px; color: var(--muted); padding: 10px 12px; border-radius: 10px; background: var(--bg-2); border: 1px solid var(--line); }
.mc-card-foot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 16px; padding-top: 16px; border-top: 1px dashed var(--line); }
.mc-test { flex-basis: 100%; display: flex; align-items: flex-start; gap: 8px; border-radius: 10px; padding: 9px 12px; font-size: 11.5px; line-height: 1.6; word-break: break-word; }
.mc-test svg { flex: none; margin-top: 2px; }
.mc-test.ok { color: var(--green-ink); background: var(--green-soft); border: 1px solid var(--green-border); }
.mc-test.err { color: var(--red-ink); background: var(--red-soft); border: 1px solid var(--red-border); }
.mc-test-unsaved { display: inline-block; margin-left: 8px; color: var(--amber-ink); font-weight: 700; }

@media (max-width: 820px) {
  .mc-grid, .mc-grid.three, .mc-status-grid { grid-template-columns: 1fr; }
}
</style>
