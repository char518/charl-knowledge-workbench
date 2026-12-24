<script setup>
import { ref, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import Icon from '../components/Icon.vue'
import { login, ensureAuthLoaded } from '../lib/auth.js'
import { BRAND } from '../lib/brand.js'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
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
        <div class="brand-logo" style="width:52px;height:52px;border-radius:15px">{{ BRAND.mark }}</div>
        <div>
          <div class="brand-name" style="font-size:20px">{{ BRAND.name }}</div>
          <div class="brand-sub" style="display:block">{{ BRAND.portalSub }}</div>
        </div>
      </div>
      <h1>让企业知识<br /><em>随问随答，有据可查</em></h1>
      <p>支持语雀、飞书、腾讯文档与本地文档统一接入，基于混合检索与证据溯源的回答体验。</p>
      <div class="login-features">
        <span><Icon name="layers" :size="14" />分层知识管理</span>
        <span><Icon name="search" :size="14" />混合检索 + 重排</span>
        <span><Icon name="shield" :size="14" />RBAC 与密级保护</span>
      </div>
    </div>
    <div class="login-panel">
      <form class="login-card card" @submit.prevent="submit">
        <div class="eyebrow">WELCOME BACK</div>
        <h2>登录知识库工作台</h2>
        <p class="login-tip">普通员工登录后进入问答门户；管理员登录后进入管理后台。</p>
        <div class="field">
          <label>账号</label>
          <input v-model="username" class="input" autocomplete="username" placeholder="请输入用户名" />
        </div>
        <div class="field">
          <label>密码</label>
          <input v-model="password" type="password" class="input" autocomplete="current-password" placeholder="请输入密码" />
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
