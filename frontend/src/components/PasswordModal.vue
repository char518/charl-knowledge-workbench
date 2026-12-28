<script setup>
import { ref } from 'vue'
import Modal from './Modal.vue'
import Icon from './Icon.vue'
import { api } from '../lib/api.js'
import { toast } from '../store.js'

const emit = defineEmits(['close'])
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const showNew = ref(false)
const busy = ref(false)

async function submit() {
  if (!oldPassword.value) return toast('请输入当前密码', 'error')
  if (newPassword.value.length < 10) return toast('新密码至少需要 10 位', 'error')
  if (!/[A-Za-z]/.test(newPassword.value) || !/\d/.test(newPassword.value)) {
    return toast('新密码需同时包含字母与数字', 'error')
  }
  if (newPassword.value !== confirmPassword.value) return toast('两次输入的新密码不一致', 'error')
  busy.value = true
  try {
    await api.changePassword(oldPassword.value, newPassword.value)
    toast('密码已更新，请使用新密码登录', 'success')
    emit('close')
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Modal title="修改登录密码" width="440px" @close="!busy && emit('close')">
    <template #desc><p>密码需至少 10 位，且同时包含字母与数字。修改后其他设备会话将失效。</p></template>
    <div class="field">
      <label>当前密码</label>
      <input v-model="oldPassword" type="password" autocomplete="current-password" class="input" placeholder="输入当前密码" />
    </div>
    <div class="field">
      <label>新密码</label>
      <div class="input-with-icon">
        <input v-model="newPassword" :type="showNew ? 'text' : 'password'" autocomplete="new-password" class="input" placeholder="至少 10 位，包含字母和数字" />
        <button type="button" class="input-eye" :aria-label="showNew ? '隐藏密码' : '显示密码'" @click="showNew = !showNew">
          <Icon :name="showNew ? 'eye-off' : 'eye'" :size="15" />
        </button>
      </div>
    </div>
    <div class="field" style="margin-bottom:0">
      <label>确认新密码</label>
      <input v-model="confirmPassword" :type="showNew ? 'text' : 'password'" autocomplete="new-password" class="input" placeholder="再次输入新密码" @keyup.enter="submit" />
    </div>
    <template #footer>
      <button class="btn" :disabled="busy" @click="emit('close')">取消</button>
      <button class="btn primary" :disabled="busy" @click="submit"><span v-if="busy" class="spin" />确认修改</button>
    </template>
  </Modal>
</template>
