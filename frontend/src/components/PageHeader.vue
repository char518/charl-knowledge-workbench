<script setup>
defineProps({ eyebrow: { type: String, default: '' }, title: { type: String, default: '' } })
</script>

<template>
  <header class="page-head page-enter">
    <div class="page-head-main">
      <h1>{{ title }}</h1>
      <div v-if="$slots.desc" class="page-desc"><slot name="desc" /></div>
    </div>
    <div v-if="$slots.actions" class="page-actions"><slot name="actions" /></div>
  </header>
</template>
