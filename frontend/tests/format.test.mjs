import test from 'node:test'
import assert from 'node:assert/strict'
import { renderMarkdown, escapeHtml, renderSnippet, extractTable, fmtBytes } from '../src/lib/format.js'

test('escapeHtml neutralizes tags and quotes', () => {
  assert.equal(escapeHtml('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;')
})

test('renderMarkdown escapes before transforming (no stored XSS)', () => {
  const html = renderMarkdown('# 标题\n\n<script>alert(1)</script>\n\n- **加粗** [1]')
  assert.ok(!html.includes('<script>'))
  assert.ok(html.includes('&lt;script&gt;'))
  assert.ok(html.includes('<strong>加粗</strong>'))
  assert.ok(html.includes('data-cite="1"'))
})

test('renderMarkdown links only http(s)', () => {
  const html = renderMarkdown('[x](javascript:alert(1)) [y](https://ok.example)')
  assert.ok(!html.includes('href="javascript:'))
  assert.ok(html.includes('href="https://ok.example"'))
})

test('renderSnippet strips raw html tags', () => {
  const html = renderSnippet('<b>文本</b><script>bad()</script>')
  assert.ok(!html.includes('<script>'))
  assert.ok(html.includes('文本'))
})

test('extractTable parses markdown and html tables', () => {
  const md = extractTable('| a | b |\n| --- | --- |\n| 1 | 2 |')
  assert.deepEqual(md.header, ['a', 'b'])
  const ht = extractTable('<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>')
  assert.deepEqual(ht.rows, [['1', '2']])
})

test('fmtBytes', () => {
  assert.equal(fmtBytes(0), '0 B')
  assert.equal(fmtBytes(2048), '2.0 KB')
})

test('renderMarkdown wraps code blocks with language and copy button', () => {
  const html = renderMarkdown('```python\nprint("<x>")\n```\n\n*斜体* ~~删除~~\n\n---')
  assert.ok(html.includes('class="md-code-wrap"'))
  assert.ok(html.includes('data-copy-code'))
  assert.ok(html.includes('python'))
  assert.ok(html.includes('&lt;x&gt;'))
  assert.ok(html.includes('<em>斜体</em>'))
  assert.ok(html.includes('<del>删除</del>'))
  assert.ok(html.includes('<hr class="md-hr" />'))
})

test('renderMarkdown keeps brackets inside inline code untouched', () => {
  const html = renderMarkdown('示例 `arr[0]` 与正文引用 [1]')
  assert.ok(html.includes('<code>arr[0]</code>'))
  assert.ok(html.includes('data-cite="1"'))
  assert.ok(!html.includes('data-cite="0"'))
})
