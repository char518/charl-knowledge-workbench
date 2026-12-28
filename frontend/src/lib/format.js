export function fmtBytes(n) {
  if (!n) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function fmtTime(iso, smart = true) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const now = new Date()
  const pad = x => String(x).padStart(2, '0')
  if (smart) {
    const diff = now - d
    if (diff < 60_000) return '刚刚'
    if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
    if (d.toDateString() === now.toDateString()) return `${pad(d.getHours())}:${pad(d.getMinutes())}`
    const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1)
    if (d.toDateString() === yesterday.toDateString()) return `昨天 ${pad(d.getHours())}:${pad(d.getMinutes())}`
    if (now - d < 7 * 86_400_000) return `${Math.max(2, Math.floor(diff / 86_400_000))} 天前`
  }
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function fmtDate(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export function fmtNum(n) {
  if (n == null) return '—'
  return Number(n).toLocaleString('zh-CN')
}

export function fileBadge(ext) {
  const e = String(ext || '').toLowerCase()
  if (e === 'pdf') return { label: 'PDF', tone: 'red' }
  if (e === 'docx' || e === 'doc') return { label: 'DOCX', tone: 'blue' }
  if (e === 'md' || e === 'markdown') return { label: 'MD', tone: 'violet' }
  if (['png', 'jpg', 'jpeg', 'webp', 'tiff'].includes(e)) return { label: 'IMG', tone: 'amber' }
  if (e === 'csv' || e === 'tsv') return { label: 'CSV', tone: 'green' }
  return { label: (e || 'FILE').toUpperCase(), tone: 'gray' }
}

export function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
}

function inline(s) {
  const codes = []
  let out = escapeHtml(s).replace(/`([^`]+)`/g, (_, code) => {
    const idx = codes.length
    codes.push(`<code>${code}</code>`)
    return `\u0000CODE${idx}\u0000`
  })
  out = out
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/~~(.+?)~~/g, '<del>$1</del>')
    .replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/\[(\d{1,3})\](?!\()/g, '<button class="citation" data-cite="$1" title="查看来源 $1">$1</button>')
    .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
  return out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codes[Number(i)] || '')
}

export function renderMarkdown(text) {
  const lines = String(text || '').split('\n')
  const html = []
  let list = null
  let i = 0
  const closeList = () => { if (list) { html.push(`</${list}>`); list = null } }
  while (i < lines.length) {
    const line = lines[i]
    const t = line.trim()
    if (!t) { closeList(); i++; continue }
    if (t.startsWith('```')) {
      closeList()
      const lang = t.slice(3).trim().replace(/[^a-zA-Z0-9_+#.-]/g, '').slice(0, 20)
      const code = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) { code.push(lines[i]); i++ }
      i++
      const safeLang = escapeHtml(lang || 'text')
      const safeCode = escapeHtml(code.join('\n'))
      html.push(
        `<div class="md-code-wrap"><div class="md-code-head"><span class="md-code-lang">${safeLang}</span>` +
        `<button type="button" class="md-copy-btn" data-copy-code>复制</button></div>` +
        `<pre class="md-code"><code>${safeCode}</code></pre></div>`
      )
      continue
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(t)) { closeList(); html.push('<hr class="md-hr" />'); i++; continue }
    const h = t.match(/^(#{1,4})\s+(.+)$/)
    if (h) { closeList(); html.push(`<h${h[1].length + 2}>${inline(h[2])}</h${h[1].length + 2}>`); i++; continue }
    if (/^\|.+\|$/.test(t) && /^\|[\s:|-]+\|$/.test((lines[i + 1] || '').trim())) {
      closeList()
      const header = t.slice(1, -1).split('|').map(x => x.trim())
      i += 2
      const rows = []
      while (i < lines.length && /^\s*\|.+\|\s*$/.test(lines[i])) {
        rows.push(lines[i].trim().slice(1, -1).split('|').map(x => x.trim()))
        i++
      }
      html.push('<div class="md-table-wrap"><table class="md-table"><thead><tr>' + header.map(x => `<th>${inline(x)}</th>`).join('') + '</tr></thead><tbody>' +
        rows.map(r => '<tr>' + r.map(x => `<td>${inline(x)}</td>`).join('') + '</tr>').join('') + '</tbody></table></div>')
      continue
    }
    if (t.startsWith('> ')) {
      closeList()
      const quote = []
      while (i < lines.length && lines[i].trim().startsWith('> ')) { quote.push(lines[i].trim().slice(2)); i++ }
      html.push(`<blockquote>${inline(quote.join(' '))}</blockquote>`)
      continue
    }
    const li = t.match(/^[-•*]\s+(.+)$/)
    if (li) {
      if (list !== 'ul') { closeList(); html.push('<ul>'); list = 'ul' }
      html.push(`<li>${inline(li[1])}</li>`); i++; continue
    }
    const oli = t.match(/^(\d+)[.、]\s+(.+)$/)
    if (oli) {
      if (list !== 'ol') { closeList(); html.push('<ol>'); list = 'ol' }
      html.push(`<li>${inline(oli[2])}</li>`); i++; continue
    }
    closeList()
    html.push(`<p>${inline(t)}</p>`)
    i++
  }
  closeList()
  return html.join('')
}


function decodeEntities(s) {
  return String(s).replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'")
}

export function extractTable(text) {
  const src = String(text || '')
  if (/<table[\s>]/i.test(src)) {
    const rows = [...src.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/gi)].map(m => {
      const cells = [...m[1].matchAll(/<t[dh][^>]*>([\s\S]*?)<\/t[dh]>/gi)].map(c => decodeEntities(c[1].replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()))
      return cells
    }).filter(r => r.some(Boolean))
    if (rows.length) return { header: rows[0], rows: rows.slice(1), kind: 'html' }
  }
  const lines = src.split('\n')
  let start = -1
  for (let i = 0; i < lines.length; i++) if (/^\s*\|.+\|\s*$/.test(lines[i])) { start = i; break }
  if (start >= 0) {
    const raw = []
    let i = start
    while (i < lines.length && /^\s*\|.+\|\s*$/.test(lines[i])) { raw.push(lines[i].trim()); i++ }
    const cells = line => line.slice(1, -1).split('|').map(x => x.trim())
    const parsed = raw.map(cells)
    if (raw.length >= 2 && /^\|[\s:|-]+\|$/.test(raw[1])) {
      return { header: parsed[0], rows: parsed.slice(2), kind: 'markdown' }
    }
    // PDF text tables often have no separator row: first row is the header.
    if (parsed.length >= 2 && parsed[0].length >= 2 && parsed.slice(1).every(r => r.length >= 2)) {
      return { header: parsed[0], rows: parsed.slice(1), kind: 'plain-table' }
    }
  }
  return null
}


export function highlightRaw(rawText, terms = []) {
  const raw = String(rawText ?? '')
  const list = [...new Set((terms || []).filter(t => t && t.length > 1))].sort((a, b) => b.length - a.length).slice(0, 16)
  if (!list.length) return escapeHtml(raw)
  const pattern = new RegExp(list.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi')
  const out = []
  let pos = 0
  for (const m of raw.matchAll(pattern)) {
    out.push(escapeHtml(raw.slice(pos, m.index)))
    out.push('<span class="hit">' + escapeHtml(m[0]) + '</span>')
    pos = m.index + m[0].length
  }
  out.push(escapeHtml(raw.slice(pos)))
  return out.join('')
}

export function highlightHtml(escaped, terms = []) {
  let out = String(escaped)
  const list = [...new Set((terms || []).filter(t => t && t.length > 1))].sort((a, b) => b.length - a.length).slice(0, 16)
  for (const t of list) {
    const safe = escapeHtml(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    out = out.replace(new RegExp(safe, 'gi'), m => `<span class="hit">${m}</span>`)
  }
  return out
}

export function renderTablePreview(table, { limit = 4, terms = [] } = {}) {
  if (!table || !table.header?.length) return ''
  const rows = table.rows.slice(0, limit)
  const head = table.header.map(h => `<th>${highlightRaw(h, terms)}</th>`).join('')
  const body = rows.map(r => '<tr>' + table.header.map((_, i) => `<td>${highlightRaw(r[i] || '', terms)}</td>`).join('') + '</tr>').join('')
  const more = table.rows.length > limit ? `<div class="table-more">还有 ${table.rows.length - limit} 行，展开可查看完整表格</div>` : ''
  return `<div class="mini-table-wrap"><table class="mini-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${more}`
}

export function renderSnippet(text, terms = [], limit = 4, maxChars = 600) {
  const table = extractTable(text)
  if (table && table.header.length >= 2 && table.rows.length) return renderTablePreview(table, { limit, terms })
  let plain = String(text || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
  if (plain.length > maxChars) plain = plain.slice(0, maxChars - 1) + '…'
  return `<p class="snippet-text">${highlightRaw(plain, terms)}</p>`
}

export function renderChunkContent(text) {
  const raw = String(text || '')
  const table = extractTable(raw)
  if (table && table.rows.length) return renderTablePreview(table, { limit: 40 })
  return renderMarkdown(raw)
}
