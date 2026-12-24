<script setup>
import { computed, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { openGaps, researchSummary } from '../lib/research.js'

const props = defineProps({
  state: { type: Object, required: true },
  streaming: { type: Boolean, default: false }
})

const expanded = ref(props.streaming)
watch(() => props.streaming, v => { expanded.value = v })

const STATUS = {
  pending: { label: '待检索', cls: 'idle' },
  searching: { label: '检索中', cls: 'active' },
  covered: { label: '已覆盖', cls: 'done' },
  gap: { label: '有缺口', cls: 'warn' }
}
const summary = computed(() => researchSummary(props.state))
const gaps = computed(() => openGaps(props.state))
const subText = id => props.state.subQuestions.find(q => q.id === id)?.question || id
const degradedText = computed(() => {
  if (props.state.degraded === 'sensitive_blocked') return '命中机密知识库：已阻断外发，报告为本地安全生成'
  if (props.state.degraded === 'no_llm') return '未配置大模型：已降级为多路检索 + 本地抽取报告'
  return ''
})
</script>

<template>
  <div class="research-trail" :class="{ streaming }" @click.stop>
    <button class="rt-head" type="button" @click="expanded = !expanded">
      <Icon name="wand" :size="13" />
      <b>深度研究</b>
      <span class="rt-summary">{{ summary }}</span>
      <span v-if="streaming" class="spin" />
      <Icon :name="expanded ? 'chevron-down' : 'chevron-right'" :size="13" />
    </button>
    <div v-if="expanded" class="rt-body">
      <div v-if="state.strategy" class="rt-strategy">{{ state.strategy }}</div>
      <div class="rt-subs">
        <div v-for="q in state.subQuestions" :key="q.id" class="rt-sub">
          <span class="rt-sub-status" :class="STATUS[q.status]?.cls || 'idle'">
            <span v-if="q.status === 'searching' && streaming" class="spin" />
            <Icon v-else-if="q.status === 'covered'" name="check" :size="10" />
            {{ STATUS[q.status]?.label || q.status }}
          </span>
          <span class="rt-sub-q" :title="q.reason">{{ q.question }}</span>
        </div>
      </div>
      <div v-if="state.rounds.length" class="rt-rounds">
        <div v-for="r in state.rounds" :key="r.round" class="rt-round">
          <div class="rt-round-head">第 {{ r.round }} 轮 · {{ r.queries.length }} 个查询 · 新增 {{ r.newChunks }} 片段</div>
          <div v-for="(q, i) in r.queries" :key="i" class="rt-query">
            <Icon name="search" :size="10" />
            <span class="rt-q-text">{{ q.query }}</span>
            <span class="rt-q-meta" :class="{ ok: q.sufficient }">{{ q.picked }}/{{ q.hits }} 命中</span>
          </div>
        </div>
      </div>
      <div v-if="gaps.length" class="rt-gaps">
        <div v-for="g in gaps" :key="g.subId" class="rt-gap">
          <Icon name="alert" :size="10" />
          <span>{{ subText(g.subId) }}：{{ g.reason || '证据不足' }}</span>
        </div>
      </div>
      <div v-if="degradedText" class="rt-note">{{ degradedText }}</div>
      <div v-if="state.partial" class="rt-note warn">研究被中断，以上为已完成部分。</div>
    </div>
  </div>
</template>
