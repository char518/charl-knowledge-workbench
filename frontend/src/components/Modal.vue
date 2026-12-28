<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'
defineProps({ title: String, width: { type: String, default: '520px' } })
const emit = defineEmits(['close'])
const modalEl = ref(null)
const prevOverflow = document.body.style.overflow
function onKey(e) { if (e.key === 'Escape') emit('close') }
onMounted(() => {
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', onKey)
  requestAnimationFrame(() => modalEl.value?.focus())
})
onBeforeUnmount(() => {
  document.body.style.overflow = prevOverflow
  window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <Teleport to="body">
    <div class="modal-backdrop" @click.self="emit('close')">
      <div ref="modalEl" class="modal" role="dialog" aria-modal="true" tabindex="-1" :style="{ width }">
        <div class="modal-head">
          <div style="min-width:0">
            <h3>{{ title }}</h3>
            <slot name="desc" />
          </div>
          <button class="icon-btn" aria-label="关闭" @click="emit('close')"><Icon name="x" :size="17" /></button>
        </div>
        <div class="modal-body"><slot /></div>
        <div v-if="$slots.footer" class="modal-foot"><slot name="footer" /></div>
      </div>
    </div>
  </Teleport>
</template>
