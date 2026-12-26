import { test } from 'node:test'
import assert from 'node:assert/strict'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { parseReport, inlineText } from '../src/reader.ts'
import { articleFields, webUrl } from '../src/reportFields.ts'

const render = children => renderToString(h('article', children))

test('archived reports render their own bold title and sections, preserving prose and bullet emphasis', async () => {
  const source = [
    '**收盘复盘｜市场回顾**', '',
    '先看 **成交额**，再看[公告原文](https://example.org/notice.pdf)。', '',
    '**你的持仓｜按最近确认数量**',
    '- **示例标的**：成本 **12.37 元（-9.97%）**。', '',
    '**市场温度。** 指数变化 **+0.21%**。', '',
    '**风险提示**', '示例条件。'
  ].join('\n')
  const data = Object.freeze({ summary:'摘要', report_markdown:source, note:'另附说明' })
  const article = articleFields(data)
  assert.equal(article.source, source)
  assert.equal(article.summary, '摘要')
  assert.equal(article.used.has('note'), false)
  const view = parseReport(article.source, 'AI 复盘', 'a')
  assert.equal(view.title, '收盘复盘｜市场回顾')
  assert.deepEqual(view.chapters.map(x => [x.text, x.tone]), [
    ['你的持仓｜按最近确认数量','positions'], ['市场温度。',''], ['风险提示','risk']
  ])
  const body = await render(view.body)
  assert.match(body, /<ul><li>.*<strong>示例标的<\/strong>.*<strong>12.37 元（-9.97%）<\/strong>/)
  assert.match(body, /<p> 指数变化 <strong>\+0.21%<\/strong>/)
  assert.match(body, /class="reader-chapter risk".*示例条件。/)
  assert.match(body, /href="https:\/\/example.org\/notice.pdf" target="_blank" rel="noopener noreferrer nofollow"/)
  assert.doesNotMatch(body, /收盘复盘|\*\*|report_markdown/)
})

test('standard Markdown, repeated headings, tables, links, quotes, code and ordered lists', async () => {
  const source = [
    '# 市场回顾', '', '## 附录', '', '> 示例', '', '|分类|变化|', '|---|---|', '|甲|0.1%|',
    '', '---', '', '### 附录', '', '3. 条件', '4. 结果', '', '~~~', '<p>示例</p>', '~~~',
    '', 'https://example.org/news'
  ].join('\n')
  const view = parseReport(source, '默认标题', 'v-2')
  assert.equal(view.title, '市场回顾')
  assert.deepEqual(view.chapters.map(x => x.id), ['v-2-1','v-2-2'])
  const body = await render(view.body)
  for (const expected of ['<table>', '<th>', '<td>', '<blockquote>', '<hr>', '<ol start="3">',
    '<pre><code>&lt;p&gt;示例&lt;/p&gt;', 'href="https://example.org/news"', 'id="v-2-2"']) {
    assert.ok(body.includes(expected), expected)
  }
})

test('HTML remains text, no embedded requests or active non-web destinations', async () => {
  const source = [
    '<img src="unsafe" onerror="alert(1)">', '<script>alert(2)</script>',
    '[甲](javascript:alert(3)) [乙](data:text/html,abc) [丙](//example.org) [丁](/api/v1)',
    '[戊](https://u:p@example.org/a)', '![图片](https://example.org/img.png)',
    '[正常链接](http://example.org/report)'
  ].join('\n\n')
  const view = parseReport(source, '默认标题', 'a')
  for (const html of [await render(view.body), await render(inlineText(source))]) {
    assert.doesNotMatch(html, /<(?:img|script|iframe|svg)\b|\bsrc=\x22|href="(?:javascript:|data:|\/|https:\/\/u:)/i)
    assert.match(html, /&lt;script&gt;/)
    assert.match(html, /referrerpolicy="no-referrer"/)
    assert.match(html, /href="http:\/\/example.org\/report"/)
  }
  for (const value of [undefined, '', '#x', 'mailto:user@example.org', 'https:/example.org',
    'http:///example.org', 'http://u:p@example.org', 'https://a\\b', 'http://a\nb']) {
    assert.equal(webUrl(value), undefined)
  }
  assert.equal(webUrl('HTTPS://EXAMPLE.ORG/a?q=1'), 'https://example.org/a?q=1')
})

test('select a single body without swallowing other archive fields or duplicate summaries', () => {
  const data = { title:'标题', report_markdown:'  ', content_markdown:' 正文\r\n', summary:'正文', markdown:'补充' }
  const article = articleFields(data)
  assert.equal(article.title, '标题')
  assert.equal(article.source, ' 正文\r\n')
  assert.equal(article.summary, '')
  assert.equal(article.used.has('markdown'), false)
  assert.equal(articleFields({summary:'旧摘要'}, 'ai_analysis').source, '旧摘要')
  assert.equal(articleFields('早期格式', 'ai_analysis').source, '早期格式')
  assert.equal(articleFields({content:'历史正文'}, 'ai_analysis').source, '历史正文')
  assert.equal(articleFields({content:'不涉及复盘的普通字段', summary:'简报'}, 'market_summary'), undefined)
  for (const data of [null, [], {}, {report_markdown:'   '}, {report_markdown:123}]) {
    assert.equal(articleFields(data, 'ai_analysis'), undefined)
  }
})

test('plain reports remain readable and oversized or empty documents fall back to source', async () => {
  const view = parseReport('普通文字\n下一行', '标题', 'a')
  assert.equal(view.title, '标题')
  assert.equal(parseReport('**风险提示**\n\n说明', '标题', 'a').chapters[0].tone, 'risk')
  assert.deepEqual(view.chapters, [])
  assert.match(await render(view.body), /普通文字<br>下一行/)
  for (const content of ['', 'x'.repeat(256001), '- 一\n'.repeat(5500)]) {
    assert.equal(parseReport(content, '标题', 'a').raw, true)
  }
})
