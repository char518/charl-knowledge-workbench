// DeepResearch 事件折叠与展示状态（纯函数，node --test 可测）

export function emptyResearch() {
  return {
    subQuestions: [], rounds: [], reflections: [], stats: null,
    planner: null, strategy: '', status: 'planning', degraded: null, partial: false
  }
}

export function applyResearchEvent(state, event, data) {
  const s = state || emptyResearch()
  if (event === 'research_plan') {
    s.subQuestions = (data.subQuestions || []).map(q => ({ ...q, status: q.status || 'pending' }))
    s.planner = data.planner || 'heuristic'
    s.strategy = data.strategy || ''
    s.status = 'searching'
  } else if (event === 'research_round') {
    s.rounds = [...s.rounds, data]
    const covered = new Set((data.queries || []).filter(q => q.sufficient && q.picked > 0).map(q => q.subId))
    s.subQuestions = s.subQuestions.map(q =>
      covered.has(q.id) ? { ...q, status: 'covered' } : q.status === 'covered' ? q : { ...q, status: 'searching' })
    s.status = 'reflecting'
  } else if (event === 'research_reflection') {
    s.reflections = [...s.reflections, data]
    const cov = new Set(data.covered || [])
    const gap = new Set((data.gaps || []).map(g => g.subId))
    s.subQuestions = s.subQuestions.map(q =>
      cov.has(q.id) ? { ...q, status: 'covered' } : gap.has(q.id) ? { ...q, status: 'gap' } : q)
    s.status = (data.nextQueries || []).length ? 'searching' : 'synthesizing'
  } else if (event === 'sources') {
    s.status = 'synthesizing'
  }
  return s
}

export function researchFromMeta(meta) {
  const r = meta && meta.research
  if (!r) return null
  return {
    subQuestions: r.subQuestions || [], rounds: r.rounds || [], reflections: r.reflections || [],
    stats: r.stats || null, planner: r.planner || null, strategy: r.strategy || '',
    status: 'done', degraded: r.degraded || null, partial: !!r.partial
  }
}

// 阶段序号：0 规划 1 检索 2 评估 3 报告 4 完成
export function researchStageIndex(state) {
  if (!state) return 0
  const map = { planning: 0, searching: 1, reflecting: 2, synthesizing: 3, done: 4 }
  return map[state.status] ?? 0
}

export function researchSummary(state) {
  if (!state) return ''
  const st = state.stats
  if (st && typeof st.rounds === 'number') {
    return `${st.rounds} 轮 · ${st.queries} 次检索 · 覆盖 ${st.covered}/${st.total}`
  }
  const last = state.rounds[state.rounds.length - 1]
  const covered = state.subQuestions.filter(q => q.status === 'covered').length
  return `${state.rounds.length} 轮 · 证据 ${last ? last.totalChunks : 0} 片段 · 覆盖 ${covered}/${state.subQuestions.length}`
}

export function openGaps(state) {
  if (!state || !state.reflections.length) return []
  const last = state.reflections[state.reflections.length - 1]
  const covered = new Set(state.subQuestions.filter(q => q.status === 'covered').map(q => q.id))
  return (last.gaps || []).filter(g => !covered.has(g.subId))
}
