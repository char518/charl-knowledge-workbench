<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api } from '../../lib/api.js'
import { toast } from '../../store.js'

const kbs = ref([])
const users = ref([])
const loading = ref(true)
const editing = ref(null)
const deleting = ref(null)
const permsKb = ref(null)
const permMap = ref({})
const busy = ref(false)
const form = ref(blankForm())

function blankForm() {
  return {
    slug: '', name: '', description: '', visibility: 'public', classification: 'L2',
    allow_external_llm: true, default_strategy: 'auto', sample_questions_text: '',
    rc_mode: '', rc_topk: '', rc_minscore: '', rc_rrfk: '', rc_rerank: 'inherit', rc_qadirect: false,
    fallback_text: ''
  }
}

const classTone = { L1: 'green', L2: 'blue', L3: 'amber', L4: 'red' }

onMounted(load)
async function load() {
  loading.value = true
  try {
    const data = await api.kbs()
    kbs.value = data.knowledgeBases || []
    const u = await api.users()
    users.value = u.users || []
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}

function openCreate() {
  form.value = blankForm()
  editing.value = { __new: true }
}
function openEdit(kb) {
  form.value = {
    slug: kb.slug, name: kb.name, description: kb.description || '', visibility: kb.visibility,
    classification: kb.classification, allow_external_llm: !!kb.allow_external_llm,
    default_strategy: kb.default_strategy || 'auto',
    sample_questions_text: (kb.sample_questions || []).join('\n'),
    rc_mode: (kb.retrieval_config || {}).mode || '',
    rc_topk: (kb.retrieval_config || {}).topK ?? '',
    rc_minscore: (kb.retrieval_config || {}).minScore ?? '',
    rc_rrfk: (kb.retrieval_config || {}).rrfK ?? '',
    rc_rerank: (kb.retrieval_config || {}).rerank === true ? 'on' : (kb.retrieval_config || {}).rerank === false ? 'off' : 'inherit',
    rc_qadirect: !!(kb.retrieval_config || {}).qaDirectReply,
    fallback_text: kb.fallback_text || ''
  }
  editing.value = kb
}
function buildRetrievalConfig() {
  const f = form.value, cfg = {}
  if (f.rc_mode) cfg.mode = f.rc_mode
  if (f.rc_topk !== '' && f.rc_topk !== null) cfg.topK = Number(f.rc_topk)
  if (f.rc_minscore !== '' && f.rc_minscore !== null) cfg.minScore = Number(f.rc_minscore)
  if (f.rc_rrfk !== '' && f.rc_rrfk !== null) cfg.rrfK = Number(f.rc_rrfk)
  if (f.rc_rerank === 'on') cfg.rerank = true
  if (f.rc_rerank === 'off') cfg.rerank = false
  if (f.rc_qadirect) cfg.qaDirectReply = true
  return cfg
}
function onClassChange() {
  if (['L3', 'L4'].includes(form.value.classification)) form.value.allow_external_llm = false
}
async function save() {
  if (!form.value.name.trim()) return toast('请填写知识库名称', 'error')
  if (!editing.value.__new && !form.value.name.trim()) return
  busy.value = true
  try {
    const payload = {
      name: form.value.name.trim(), description: form.value.description,
      visibility: form.value.visibility, classification: form.value.classification,
      allow_external_llm: form.value.allow_external_llm, default_strategy: form.value.default_strategy,
      sample_questions: form.value.sample_questions_text.split('\n').map(s => s.trim()).filter(Boolean),
      retrievalConfig: buildRetrievalConfig(),
      fallbackText: form.value.fallback_text
    }
    if (editing.value.__new) {
      payload.slug = form.value.slug.trim()
      await api.createKb(payload)
      toast('知识库已创建', 'success')
    } else {
      await api.updateKb(editing.value.id, payload)
      toast('知识库已更新', 'success')
    }
    editing.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function remove() {
  if (!deleting.value) return
  busy.value = true
  try {
    await api.deleteKb(deleting.value.id)
    toast('知识库已删除', 'success')
    deleting.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function openPerms(kb) {
  permsKb.value = kb
  try {
    const data = await api.kbPermissions(kb.id)
    users.value = data.users || users.value
    const map = {}
    for (const p of data.permissions || []) map[p.user_id] = p.permission
    permMap.value = map
  } catch (e) { toast(e.message, 'error'); permsKb.value = null }
}
function togglePerm(uid, checked) {
  const next = { ...permMap.value }
  if (checked) next[uid] = 'read'
  else delete next[uid]
  permMap.value = next
}
async function savePerms() {
  if (!permsKb.value) return
  busy.value = true
  try {
    const permissions = Object.entries(permMap.value).map(([user_id, permission]) => ({ user_id, permission }))
    await api.putKbPermissions(permsKb.value.id, permissions)
    toast('知识库授权已保存', 'success')
    permsKb.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="KNOWLEDGE BASES" title="知识库管理">
      <template #actions>
        <button class="btn" @click="load"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn primary" @click="openCreate"><Icon name="plus" :size="15" />新建知识库</button>
      </template>
    </PageHeader>

    <div class="section-card card">
      <div class="card-head">
        <div><div class="eyebrow">WORKSPACES</div><h2>知识库列表</h2><div class="sub">按部门、项目或客户隔离知识资产，并配置可见范围、数据密级和外部 LLM 保护。</div></div>
        <span class="count-pill">{{ kbs.length }} 个知识库</span>
      </div>
      <div class="kb-grid">
        <div v-for="kb in kbs" :key="kb.id" class="kb-card">
          <div class="kb-card-top">
            <div class="kb-icon"><Icon name="folder" :size="18" /></div>
            <div style="min-width:0;flex:1">
              <div class="kb-name">{{ kb.name }}</div>
              <div class="kb-slug">{{ kb.slug }}</div>
            </div>
            <span class="badge" :class="kb.visibility === 'public' ? 'green' : 'amber'">{{ kb.visibility === 'public' ? '全员可见' : '授权可见' }}</span>
          </div>
          <div class="kb-desc">{{ kb.description || '暂无描述' }}</div>
          <div class="kb-meta">
            <span class="badge" :class="classTone[kb.classification] || 'gray'">{{ kb.classification }}</span>
            <span class="badge" :class="kb.allow_external_llm ? 'blue' : 'red'">{{ kb.allow_external_llm ? '允许外部 LLM' : '禁止外发 LLM' }}</span>
            <span class="kb-stat">{{ kb.doc_count }} 文档</span>
            <span class="kb-stat">{{ kb.chunk_count }} Chunks</span>
            <span v-if="kb.visibility === 'restricted'" class="kb-stat">{{ kb.member_count }} 授权成员</span>
            <span v-else class="kb-stat">全员可访问</span>
          </div>
          <div class="kb-actions">
            <button class="btn xs" @click="openPerms(kb)"><Icon name="shield" :size="12" />权限授权</button>
            <button class="btn xs" @click="openEdit(kb)"><Icon name="edit" :size="12" />编辑</button>
            <button class="btn xs danger" :disabled="kb.id === 'kb_default'" @click="deleting = kb">删除</button>
          </div>
        </div>
      </div>
    </div>

    <Modal v-if="editing" :title="editing.__new ? '新建知识库' : '编辑知识库'" width="640px" @close="!busy && (editing = null)">
      <div class="kb-form-section">
        <div class="kb-form-section-title">基本信息</div>
        <div class="form-row">
          <div class="field"><label>名称</label><input v-model="form.name" class="input" placeholder="例如：人事制度" /></div>
          <div class="field"><label>Slug</label><input v-model="form.slug" class="input" :disabled="!editing.__new" placeholder="hr-policy" /></div>
        </div>
        <div class="field" style="margin-bottom:0"><label>描述</label><input v-model="form.description" class="input" placeholder="知识库用途说明" /></div>
      </div>

      <div class="kb-form-section">
        <div class="kb-form-section-title">权限与数据安全</div>
        <div class="form-row">
          <div class="field"><label>可见范围</label>
            <select v-model="form.visibility" class="select"><option value="public">全员可见</option><option value="restricted">指定成员授权</option></select>
          </div>
          <div class="field"><label>数据密级</label>
            <select v-model="form.classification" class="select" @change="onClassChange">
              <option value="L1">L1 · 公开</option><option value="L2">L2 · 内部</option><option value="L3">L3 · 机密</option><option value="L4">L4 · 绝密</option>
            </select>
          </div>
        </div>
        <div class="form-row">
          <div class="field" style="margin-bottom:0"><label>默认切分策略</label>
            <select v-model="form.default_strategy" class="select"><option value="auto">自动判断</option><option value="structure">按章节结构</option><option value="semantic">语义聚合</option><option value="sliding">固定窗口</option><option value="table">表格优先</option><option value="qa">QA 问答对</option><option value="parent_child">父子分段</option></select>
          </div>
          <div class="field" style="margin-bottom:0"><label>外部 LLM 保护</label>
            <label class="check-line"><input v-model="form.allow_external_llm" type="checkbox" /> 允许向外部 LLM 发送命中片段</label>
            <div class="form-hint">L3 / L4 建议关闭，关闭后改用本地抽取式回答。</div>
          </div>
        </div>
      </div>

      <div class="kb-form-section">
        <div class="kb-form-section-title">检索与问答策略（单库生效）</div>
        <div class="form-row">
          <div class="field"><label>检索模式</label>
            <select v-model="form.rc_mode" class="select"><option value="">默认（混合）</option><option value="hybrid">混合 · RRF</option><option value="vector">仅向量</option><option value="bm25">仅 BM25</option></select>
          </div>
          <div class="field"><label>TopK（1~12）</label>
            <input v-model="form.rc_topk" class="input" type="number" min="1" max="12" placeholder="默认 8" />
          </div>
        </div>
        <div class="form-row">
          <div class="field"><label>相似度阈值（0~1）</label>
            <input v-model="form.rc_minscore" class="input" type="number" step="0.05" min="0" max="1" placeholder="默认 0（不过滤）" />
          </div>
          <div class="field"><label>RRF 常数 K（10~200）</label>
            <input v-model="form.rc_rrfk" class="input" type="number" min="10" max="200" placeholder="默认 60" />
          </div>
        </div>
        <div class="field"><label>重排（Reranker）</label>
          <select v-model="form.rc_rerank" class="select"><option value="inherit">跟随全局</option><option value="on">启用（需全局已配置）</option><option value="off">关闭</option></select>
        </div>
        <label class="check-line"><input v-model="form.rc_qadirect" type="checkbox" /> QA 直接回复：高置信问答对命中时直接返回标准答案（不走 LLM，更快更稳）</label>
        <div class="form-hint" style="margin-bottom:12px">阈值为相对融合分（Top1=1.0）；多库混合提问时使用全局默认。检索调试页可开启「跟随知识库配置」验证效果。</div>
        <div class="field"><label>欢迎页推荐问题（每行一条）</label>
          <textarea v-model="form.sample_questions_text" class="textarea" style="min-height:80px" placeholder="例如：新员工入职流程是什么？" />
        </div>
        <div class="field" style="margin-bottom:0"><label>证据不足兜底话术（可选，≤500 字）</label>
          <textarea v-model="form.fallback_text" class="textarea" style="min-height:66px" placeholder="例如：该问题暂无制度依据，请联系人事部确认。留空使用系统默认拒答引导。" />
        </div>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="save"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="permsKb" :title="`权限授权 · ${permsKb.name}`" width="560px" @close="permsKb = null">
      <template #desc><p>{{ permsKb.visibility === 'restricted' ? '仅以下勾选的成员可以访问此知识库。' : '当前为全员可见；勾选成员可用于后续切换为「指定成员授权」。' }}</p></template>
      <div class="perm-list">
        <label v-for="u in users" :key="u.id" class="perm-row">
          <input type="checkbox" :checked="!!permMap[u.id]" @change="togglePerm(u.id, $event.target.checked)" />
          <div class="perm-avatar">{{ (u.display_name || u.username).slice(0, 1) }}</div>
          <div style="flex:1;min-width:0">
            <div style="font-size:12.5px;font-weight:600">{{ u.display_name }} <span style="color:var(--muted-2);font-weight:400">@{{ u.username }}</span></div>
            <div style="font-size:10.5px;color:var(--muted-2)">{{ u.department || '—' }} · {{ u.role === 'admin' ? '管理员' : '普通员工' }}</div>
          </div>
          <span class="badge gray">{{ u.status === 'active' ? '启用' : '停用' }}</span>
        </label>
      </div>
      <template #footer>
        <button class="btn" @click="permsKb = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="savePerms"><span v-if="busy" class="spin" />保存授权</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除知识库" width="460px" @close="deleting = null">
      <template #desc><p>确认删除知识库《{{ deleting.name }}》？仅当知识库下没有文档时才可删除。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" :disabled="busy" @click="remove">确认删除</button>
      </template>
    </Modal>
  </div>
</template>
