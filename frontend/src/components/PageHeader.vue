<script setup>
defineProps({ eyebrow: { type: String, default: 'WORKSPACE' }, title: { type: String, default: '' } })
</script>

<template>
  <header class="page-head card page-enter">
    <div style="min-width:0">
      <div class="eyebrow">{{ eyebrow }}</div>
      <h1>{{ title }}</h1>
      <div v-if="$slots.desc" class="page-desc"><slot name="desc" /></div>
    </div>
    <div class="page-actions"><slot name="actions" /></div>
  </header>
</template>
