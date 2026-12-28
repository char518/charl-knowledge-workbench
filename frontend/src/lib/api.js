const BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '')
export const API_BASE = BASE

// 令牌只存内存：持久会话依赖 HttpOnly Cookie，避免 localStorage 副本被 XSS 读走（R-12）
let authToken = ''

export function setAuthToken(token) {
  authToken = token || ''
  try { localStorage.removeItem('rag_token') } catch {}
}

export function getAuthToken() { return authToken }

function authHeaders(extra = {}) {
  const h = { ...extra }
  if (authToken) h.Authorization = `Bearer ${authToken}`
  return h
}

async function parseResponse(res, path = '') {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/api/auth/') && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('auth-expired'))
    }
    const err = new Error(data.error || data.detail || `请求失败 (${res.status})`)
    err.status = res.status
    throw err
  }
  return data
}

async function request(path, options = {}) {
  const res = await fetch(BASE + path, {
    credentials: 'include',
    ...options,
    headers: authHeaders({ 'Content-Type': 'application/json', ...(options.headers || {}) })
  })
  return parseResponse(res, path)
}

async function requestForm(path, formData) {
  const res = await fetch(BASE + path, {
    method: 'POST',
    credentials: 'include',
    body: formData,
    headers: authHeaders()
  })
  return parseResponse(res, path)
}

async function streamSSE(path, options, handlers = {}, signal) {
  const res = await fetch(BASE + path, {
    method: 'POST',
    credentials: 'include',
    ...options,
    headers: authHeaders({ 'Content-Type': 'application/json', ...(options?.headers || {}) }),
    signal
  })
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    const err = new Error(data.error || '请求失败')
    err.status = res.status
    throw err
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      let event = 'message'
      const dataLines = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
      }
      if (!dataLines.length) continue
      let data
      try { data = JSON.parse(dataLines.join('\n')) } catch { continue }
      if (handlers[event]) handlers[event](data)
    }
  }
}

export const api = {
  // auth
  login: (username, password) => request('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => request('/api/auth/logout', { method: 'POST', body: '{}' }),
  me: () => request('/api/auth/me'),
  authSession: () => request('/api/auth/session'),
  changePassword: (old_password, new_password) => request('/api/auth/password', { method: 'POST', body: JSON.stringify({ old_password, new_password }) }),

  // health/stats
  health: () => request('/api/health'),
  stats: () => request('/api/stats'),
  branding: () => request('/api/branding'),
  saveBranding: payload => request('/api/admin/branding', { method: 'PUT', body: JSON.stringify(payload) }),

  // model config
  modelConfig: () => request('/api/model-config'),
  saveModelConfig: payload => request('/api/model-config', { method: 'PUT', body: JSON.stringify(payload) }),
  testModelConfig: (target, overrides = {}) => request('/api/model-config/test', { method: 'POST', body: JSON.stringify({ target, overrides }) }),

  // knowledge bases
  kbs: () => request('/api/kbs'),
  kbTags: (kbIds = []) => {
    const qs = kbIds.length ? '?kbIds=' + encodeURIComponent(kbIds.join(',')) : ''
    return request('/api/kbs/tags' + qs)
  },
  createKb: payload => request('/api/kbs', { method: 'POST', body: JSON.stringify(payload) }),
  updateKb: (id, payload) => request('/api/kbs/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteKb: id => request('/api/kbs/' + id, { method: 'DELETE' }),
  kbPermissions: id => request(`/api/kbs/${id}/permissions`),
  putKbPermissions: (id, permissions) => request(`/api/kbs/${id}/permissions`, { method: 'PUT', body: JSON.stringify({ permissions }) }),

  // users
  users: () => request('/api/users'),
  createUser: payload => request('/api/users', { method: 'POST', body: JSON.stringify(payload) }),
  updateUser: (id, payload) => request('/api/users/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteUser: id => request('/api/users/' + id, { method: 'DELETE' }),

  // documents / ingestion
  documents: (params = {}) => request('/api/documents?' + new URLSearchParams(params)),
  document: id => request('/api/documents/' + encodeURIComponent(id)),
  documentPreview: id => request('/api/documents/' + encodeURIComponent(id) + '/preview'),
  uploadFiles: (files, kbId, strategy = 'auto') => {
    const fd = new FormData()
    for (const f of files) fd.append('files', f, f.name)
    fd.append('kb_id', kbId)
    fd.append('strategy', strategy)
    return requestForm('/api/documents/upload', fd)
  },
  upload: payload => request('/api/documents', { method: 'POST', body: JSON.stringify(payload) }),
  ingestText: payload => request('/api/ingest/text', { method: 'POST', body: JSON.stringify(payload) }),
  ingestUrl: payload => request('/api/ingest/url', { method: 'POST', body: JSON.stringify(payload) }),
  removeDocument: id => request('/api/documents/' + id, { method: 'DELETE' }),
  batchDocuments: payload => request('/api/documents/batch', { method: 'POST', body: JSON.stringify(payload) }),
  updateDocument: (id, payload) => request('/api/documents/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  boundaryView: docId => request('/api/chunks/boundary-view?doc=' + encodeURIComponent(docId)),
  splitChunk: (id, at) => request(`/api/chunks/${id}/split`, { method: 'POST', body: JSON.stringify({ at }) }),
  mergeChunks: ids => request('/api/chunks/merge', { method: 'POST', body: JSON.stringify({ ids }) }),
  moveBoundary: payload => request('/api/chunks/move-boundary', { method: 'POST', body: JSON.stringify(payload) }),
  readiness: () => request('/api/admin/readiness'),
  reindex: (id, strategy) => request(`/api/documents/${id}/reindex`, { method: 'POST', body: JSON.stringify({ strategy }) }),

  // chunks
  chunks: (params = {}) => request('/api/chunks?' + new URLSearchParams(params)),
  chunk: id => request('/api/chunks/' + id),
  updateChunk: (id, payload) => request('/api/chunks/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  removeChunk: id => request('/api/chunks/' + id, { method: 'DELETE' }),

  // retrieval
  retrieval: payload => request('/api/retrieval', { method: 'POST', body: JSON.stringify(payload) }),

  // sessions & chat
  sessions: (params = {}) => request('/api/sessions?' + new URLSearchParams(params)),
  session: id => request('/api/sessions/' + id),
  createSession: payload => request('/api/sessions', { method: 'POST', body: JSON.stringify(payload || {}) }),
  removeSession: id => request('/api/sessions/' + id, { method: 'DELETE' }),
  renameSession: (id, title) => request('/api/sessions/' + id, { method: 'PATCH', body: JSON.stringify({ title }) }),
  feedback: (messageId, payload) => request(`/api/messages/${messageId}/feedback`, { method: 'POST', body: JSON.stringify(payload) }),
  correctMessage: (messageId, payload) => request(`/api/messages/${messageId}/correction`, { method: 'POST', body: JSON.stringify(payload) }),
  correctLog: (logId, payload) => request(`/api/logs/${logId}/correction`, { method: 'POST', body: JSON.stringify(payload) }),

  // recall tests (G-04)
  recallTests: kbId => request(`/api/kbs/${kbId}/recall-tests`),
  createRecallTest: (kbId, payload) => request(`/api/kbs/${kbId}/recall-tests`, { method: 'POST', body: JSON.stringify(payload) }),
  updateRecallTest: (id, payload) => request(`/api/recall-tests/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteRecallTest: id => request(`/api/recall-tests/${id}`, { method: 'DELETE' }),
  runRecallTests: (kbId, ids = []) => request(`/api/kbs/${kbId}/recall-tests/run`, { method: 'POST', body: JSON.stringify({ ids }) }),
  recallRuns: (kbId, limit = 10) => request(`/api/kbs/${kbId}/recall-runs?limit=${limit}`),
  recallRunDetail: id => request(`/api/recall-runs/${id}`),
  regenerate: messageId => request(`/api/messages/${messageId}/regenerate`, { method: 'POST', body: '{}' }),

  // sources / jobs
  sources: () => request('/api/sources'),
  createSource: payload => request('/api/sources', { method: 'POST', body: JSON.stringify(payload) }),
  updateSource: (id, payload) => request('/api/sources/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteSource: id => request('/api/sources/' + id, { method: 'DELETE' }),
  testSource: id => request(`/api/sources/${id}/test`, { method: 'POST', body: '{}' }),
  syncSource: (id, force = false) => request(`/api/sources/${id}/sync`, { method: 'POST', body: JSON.stringify({ force }) }),
  tencentOAuthStart: id => request(`/api/sources/oauth/tencent_docs/start?source_id=${encodeURIComponent(id)}`),
  jobs: () => request('/api/jobs'),
  retryJob: id => request(`/api/jobs/${encodeURIComponent(id)}/retry`, { method: 'POST', body: '{}' }),
  job: id => request('/api/jobs/' + id),

  // logs / events
  logs: (params = {}) => request('/api/logs?' + new URLSearchParams(params)),
  audit: (params = {}) => request('/api/admin/audit?' + new URLSearchParams(params)),
  apiKeys: () => request('/api/admin/api-keys'),
  createApiKey: payload => request('/api/admin/api-keys', { method: 'POST', body: JSON.stringify(payload) }),
  updateApiKey: (id, payload) => request('/api/admin/api-keys/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  rotateApiKey: id => request(`/api/admin/api-keys/${id}/rotate`, { method: 'POST' }),
  deleteApiKey: id => request('/api/admin/api-keys/' + id, { method: 'DELETE' }),
  imBots: () => request('/api/admin/im-bots'),
  createImBot: payload => request('/api/admin/im-bots', { method: 'POST', body: JSON.stringify(payload) }),
  updateImBot: (id, payload) => request('/api/admin/im-bots/' + id, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteImBot: id => request('/api/admin/im-bots/' + id, { method: 'DELETE' }),
  testImBot: (id, message) => request(`/api/admin/im-bots/${encodeURIComponent(id)}/test`, { method: 'POST', body: JSON.stringify({ message }) }),
  usage: (days = 30) => request('/api/admin/usage?days=' + days),
  events: () => request('/api/events')
}

export async function downloadLogs(params = {}) {
  const res = await fetch(BASE + '/api/logs/export?' + new URLSearchParams(params), {
    credentials: 'include', headers: authHeaders(),
  })
  if (!res.ok) throw new Error('导出失败 (' + res.status + ')')
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'query-logs.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
}

export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.onerror = reject
    reader.readAsDataURL(file)
  })
}

export function streamChat(payload, handlers = {}, signal) {
  return streamSSE('/api/chat', { body: JSON.stringify(payload) }, handlers, signal)
}

export function streamResearch(payload, handlers = {}, signal) {
  return streamSSE('/api/research', { body: JSON.stringify(payload) }, handlers, signal)
}

export function streamRegenerate(messageId, handlers = {}, signal) {
  return streamSSE(`/api/messages/${encodeURIComponent(messageId)}/regenerate`, { body: '{}' }, handlers, signal)
}

export async function streamJobEvents(jobId, onUpdate, signal) {
  const res = await fetch(BASE + `/api/jobs/${encodeURIComponent(jobId)}/events`, {
    credentials: 'include',
    headers: authHeaders({ Accept: 'text/event-stream' }),
    signal
  })
  if (!res.ok) throw new Error('任务进度连接失败')
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      const dataLine = block.split('\n').find(l => l.startsWith('data:'))
      if (!dataLine) continue
      try { onUpdate(JSON.parse(dataLine.slice(5).trim())) } catch {}
    }
  }
}
