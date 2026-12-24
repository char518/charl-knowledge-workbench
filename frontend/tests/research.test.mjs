import test from 'node:test'
import assert from 'node:assert/strict'
import { emptyResearch, applyResearchEvent, researchFromMeta, researchStageIndex, researchSummary, openGaps } from '../src/lib/research.js'

const plan = { subQuestions: [{ id: 'sq1', question: '住宿标准', reason: 'r' }, { id: 'sq2', question: '餐补标准', reason: 'r' }], planner: 'llm', strategy: '按费用项拆解' }
const round1 = { round: 1, queries: [{ subId: 'sq1', query: '住宿标准', hits: 5, picked: 2, sufficient: true }, { subId: 'sq2', query: '餐补标准', hits: 3, picked: 0, sufficient: false }], newChunks: 2, totalChunks: 2 }
const reflect1 = { round: 1, covered: ['sq1'], gaps: [{ subId: 'sq2', reason: '缺餐补证据' }], nextQueries: [{ subId: 'sq2', query: '餐补 补贴' }], sufficient: false, reflector: 'llm' }

test('plan → searching, all pending', () => {
  const s = applyResearchEvent(emptyResearch(), 'research_plan', plan)
  assert.equal(s.status, 'searching')
  assert.equal(s.subQuestions.length, 2)
  assert.ok(s.subQuestions.every(q => q.status === 'pending'))
  assert.equal(researchStageIndex(s), 1)
})

test('round marks covered/searching then reflecting', () => {
  let s = applyResearchEvent(emptyResearch(), 'research_plan', plan)
  s = applyResearchEvent(s, 'research_round', round1)
  assert.equal(s.subQuestions[0].status, 'covered')
  assert.equal(s.subQuestions[1].status, 'searching')
  assert.equal(s.status, 'reflecting')
  assert.equal(researchStageIndex(s), 2)
})

test('reflection with nextQueries → searching + gap status', () => {
  let s = applyResearchEvent(emptyResearch(), 'research_plan', plan)
  s = applyResearchEvent(s, 'research_round', round1)
  s = applyResearchEvent(s, 'research_reflection', reflect1)
  assert.equal(s.subQuestions[1].status, 'gap')
  assert.equal(s.status, 'searching')
  assert.deepEqual(openGaps(s).map(g => g.subId), ['sq2'])
})

test('final reflection sufficient → synthesizing; sources keeps it', () => {
  let s = applyResearchEvent(emptyResearch(), 'research_plan', plan)
  s = applyResearchEvent(s, 'research_reflection', { round: 2, covered: ['sq1', 'sq2'], gaps: [], nextQueries: [], sufficient: true })
  assert.equal(s.status, 'synthesizing')
  assert.equal(researchStageIndex(s), 3)
  s = applyResearchEvent(s, 'sources', { sources: [] })
  assert.equal(s.status, 'synthesizing')
  assert.deepEqual(openGaps(s), [])
})

test('researchFromMeta rebuilds done state and summary', () => {
  const meta = { research: { version: 1, planner: 'llm', subQuestions: plan.subQuestions.map(q => ({ ...q, status: 'covered' })), rounds: [round1], reflections: [reflect1], stats: { rounds: 2, queries: 3, chunks: 4, covered: 2, total: 2 }, degraded: null } }
  const s = researchFromMeta(meta)
  assert.equal(s.status, 'done')
  assert.equal(researchStageIndex(s), 4)
  assert.equal(researchSummary(s), '2 轮 · 3 次检索 · 覆盖 2/2')
  assert.equal(researchFromMeta({}), null)
})

test('summary without stats uses live rounds', () => {
  let s = applyResearchEvent(emptyResearch(), 'research_plan', plan)
  s = applyResearchEvent(s, 'research_round', round1)
  assert.match(researchSummary(s), /1 轮 · 证据 2 片段 · 覆盖 1\/2/)
})

test('partial flag survives from meta', () => {
  const s = researchFromMeta({ research: { partial: true, subQuestions: [], rounds: [], reflections: [] } })
  assert.equal(s.partial, true)
})
