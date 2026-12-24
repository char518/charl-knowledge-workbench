<script setup>
import { computed } from 'vue'
import { renderMarkdown } from '../lib/format.js'

const props = defineProps({ text: { type: String, default: '' } })
const emit = defineEmits(['cite', 'cite-hover', 'cite-leave'])
const html = computed(() => renderMarkdown(props.text))

function onClick(e) {
  const copyBtn = e.target.closest('[data-copy-code]')
  if (copyBtn) {
    e.stopPropagation()
    const code = copyBtn.closest('.md-code-wrap')?.querySelector('code')?.textContent || ''
    navigator.clipboard?.writeText(code).then(() => {
      const prev = copyBtn.textContent
      copyBtn.textContent = '已复制'
      copyBtn.classList.add('copied')
      setTimeout(() => { copyBtn.textContent = prev; copyBtn.classList.remove('copied') }, 1600)
    }).catch(() => {})
    return
  }
  const el = e.target.closest('[data-cite]')
  if (el) {
    e.stopPropagation()
    emit('cite', Number(el.dataset.cite))
  }
}

function onMouseOver(e) {
  const el = e.target.closest('[data-cite]')
  if (el) {
    const rect = el.getBoundingClientRect()
    emit('cite-hover', { n: Number(el.dataset.cite), rect })
  }
}

function onMouseOut(e) {
  const el = e.target.closest('[data-cite]')
  if (el) {
    emit('cite-leave')
  }
}
</script>

<template>
  <div class="md-body" v-html="html" @click="onClick" @mouseover="onMouseOver" @mouseout="onMouseOut" />
</template>
