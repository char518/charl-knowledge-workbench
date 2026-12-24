<script setup>
import Icon from './Icon.vue'
import { store, dismissToast } from '../store.js'
</script>

<template>
  <Teleport to="body">
    <div class="toast-host" aria-live="polite">
      <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.tone">
        <div class="t-ico"><Icon :name="t.tone === 'error' ? 'alert' : t.tone === 'info' ? 'activity' : 'check'" :size="15" /></div>
        <div style="flex:1">
          <div class="t-title">{{ t.title || (t.tone === 'error' ? '操作失败' : '操作成功') }}</div>
          <div class="t-msg">{{ t.message }}</div>
        </div>
        <button class="icon-btn" style="width:22px;height:22px;color:rgba(255,255,255,.6)" @click="dismissToast(t.id)"><Icon name="x" :size="13" /></button>
      </div>
    </div>
  </Teleport>
</template>
