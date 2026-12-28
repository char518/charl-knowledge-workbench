<script setup>
import { ref, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import Icon from '../components/Icon.vue'
import { login, ensureAuthLoaded } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'
import { themeState, toggleThemeMode } from '../lib/theme.js'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const showPassword = ref(false)
const loading = ref(false)
const error = ref('')

onMounted(async () => {
  const user = await ensureAuthLoaded()
  if (user) router.replace(user.role === 'admin' ? '/admin/dashboard' : '/chat')
})

async function submit() {
  error.value = ''
  if (!username.value.trim() || !password.value) {
    error.value = '请输入账号和密码'
    return
  }
  loading.value = true
  try {
    const user = await login(username.value.trim(), password.value)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    if (redirect) router.replace(redirect)
    else router.replace(user.role === 'admin' ? '/admin/dashboard' : '/chat')
  } catch (e) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-art">
      <div class="login-brand">
        <div class="brand-logo" style="width:44px;height:44px;border-radius:12px;font-size:16px">{{ BRAND.mark }}</div>
        <div>
          <div class="brand-name" style="font-size:18px;color:#fff">{{ BRAND.name }}</div>
          <div class="brand-sub" style="display:block;color:#8b93a7">{{ BRAND.portalSub }}</div>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:22px">
        <h1>让企业知识<br /><em>随问随答，有据可查</em></h1>
        <p>统一接入语雀、飞书、腾讯文档与本地文件，结合向量 + BM25 混合检索、重排与多轮深度研究，让每一次回答都可精准溯源。</p>

        <div class="login-showcase" aria-hidden="true">
          <div class="ls-bar">
            <span class="ls-dots"><i /><i /><i /></span>
            <span>知识溯源问答 · Hybrid RAG</span>
            <span style="margin-left:auto;color:#6ee7b7;font-size:10.5px">● 证据门控已通过</span>
          </div>
          <div class="ls-body">
            <div class="ls-q">一线城市普通员工出差住宿与餐补标准是多少？</div>
            <div class="ls-a">
              根据《员工差旅与费用报销制度 V3.2》，一线城市（北上广深）普通员工住宿上限为 <strong>550 元/晚</strong><span class="ls-cite">1</span>，出差餐补为 <strong>120 元/天</strong><span class="ls-cite">2</span>。
            </div>
            <div class="ls-sources">
              <div class="ls-src">
                <span class="ls-cite" style="margin:0">1</span>
                <div style="min-width:0"><b>员工差旅与费用报销制度.md</b><span>住宿标准表 · p.1</span></div>
              </div>
              <div class="ls-src">
                <span class="ls-cite" style="margin:0">2</span>
                <div style="min-width:0"><b>餐补与出差补贴细则.pdf</b><span>补贴标准 · p.3</span></div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="login-features">
        <span><Icon name="layers" :size="14" />结构化切分与边界干预</span>
        <span><Icon name="search" :size="14" />Hybrid + Rerank</span>
        <span><Icon name="shield" :size="14" />RBAC 与 L1–L4 密级保护</span>
      </div>
    </div>

    <div class="login-panel">
      <button type="button" class="btn sm ghost login-theme-btn" :title="themeState.mode === 'dark' ? '切换浅色主题' : '切换暗夜主题'" @click="toggleThemeMode">
        <Icon :name="themeState.mode === 'dark' ? 'sun' : 'moon'" :size="14" />
        <span>{{ themeState.mode === 'dark' ? '浅色模式' : '暗夜模式' }}</span>
      </button>

      <form class="login-card card" @submit.prevent="submit">
        <div class="eyebrow">SIGN IN</div>
        <h2>登录知识库工作台</h2>
        <p class="login-tip">普通员工进入问答门户；管理员进入治理后台。</p>
        <div class="field">
          <label>账号</label>
          <input v-model="username" class="input" autocomplete="username" placeholder="请输入用户名" />
        </div>
        <div class="field">
          <label>密码</label>
          <div class="input-with-icon">
            <input v-model="password" :type="showPassword ? 'text' : 'password'" class="input" autocomplete="current-password" placeholder="请输入密码" />
            <button type="button" class="input-eye" :aria-label="showPassword ? '隐藏密码' : '显示密码'" @click="showPassword = !showPassword">
              <Icon :name="showPassword ? 'eye-off' : 'eye'" :size="15" />
            </button>
          </div>
        </div>
        <div v-if="error" class="login-error">{{ error }}</div>
        <button class="btn primary login-submit" :disabled="loading" type="submit">
          <span v-if="loading" class="spin" />{{ loading ? '登录中…' : '登录' }}
        </button>
        <div class="login-foot">
          <span>企业内部账号登录 · 如需开通或重置密码请联系系统管理员</span>
        </div>
      </form>
    </div>
  </div>
</template>
