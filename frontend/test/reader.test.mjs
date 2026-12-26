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

test('旧版复盘可按单换行分节，保留紧贴中文的加粗数值与原文', async () => {
  const source = [
    '**12 月 15 日收盘复盘｜量能观察**',
    '涨幅**+2.68%**，当日收盘。市场**缩量9.3%**且涨停减少。',
    '**持仓**：2,600 股。',
    '**风险提示**', '注意风险。', '多行说明。',
    '**市场温度。** 收盘。', '', '**龙虎榜。** 观察。', '',
    '**明日观察，不是买入清单。**', '- **示例标的**：观察。'
  ].join('\n')
  const view = parseReport(source, '默认标题', 'old')
  assert.equal(view.title, '12 月 15 日收盘复盘｜量能观察')
  assert.deepEqual(view.chapters.map(x => x.text), ['持仓','风险提示','市场温度。','龙虎榜。','明日观察，不是买入清单。'])
  const html = await render(view.body)
  assert.match(html, /涨幅<strong>\+2.68%<\/strong>，当日收盘。市场<strong>缩量9.3%<\/strong>且/)
  assert.match(html, /<p>2,600 股。<\/p>/)
  assert.match(html, /注意风险。<br>多行说明。/)
  assert.match(html, /<strong>示例标的<\/strong>/)
  const inline = await render(inlineText('变动**−0.52%**后，`变动**−0.52%**后`'))
  assert.match(inline, /<strong>−0.52%<\/strong>/)
  assert.match(inline, /<code>变动\*\*−0.52%\*\*后<\/code>/)
})

test('长报告已有标准标题时只收录正文标题，17 条加粗说明不进入目录', async () => {
  const sections = Array.from({ length: 32 }, (_, i) => [
    (i % 4 ? '### ' : '## ') + '章节 ' + (i + 1), '',
    i < 16 ? '**披露时间：12 月 24 日 19:03。**' : '说明', '',
    ...(i < 25 ? ['| 事项 | 进度 |', '| --- | --- |', '| 项目 | 待核对 |', ''] : [])
  ]).flat()
  const source = ['# 行情深度收盘复盘', '', '**今日结论：缩量修复，尚未确认反转。**', '', ...sections].join('\n')
  const view = parseReport(source, '复盘', 'long')
  assert.equal(view.chapters.length, 32)
  assert.ok(view.chapters.every((item,i) => item.text === '章节 ' + (i + 1)))
  const html = await render(view.body)
  assert.equal(html.match(/<strong>/g)?.length, 17)
  assert.equal(html.match(/<table>/g)?.length, 25)
})

test('带层级的持仓和风险章节框包含子标题，保留正文标签且不影响下一节', async () => {
  const source = [
    '# 深度收盘复盘', '**北京时间｜周五**', '',
    '## 1. 风险与进展', '### 公告', '**披露时间：** 12 月 25 日。', '',
    '## 2. 持仓与昨日判断', '### 示例甲', '#### 收盘', '**合计市值12,300.00元。**', '',
    '## 3. 大盘、资金与轮动', '**数据边界。** 待核对。'
  ].join('\n')
  const view = parseReport(source, '复盘', 'new')
  assert.deepEqual(view.chapters.map(c => c.level), [2,3,2,3,4,2])
  const html = await render(view.body)
  assert.match(html, /reader-chapter risk".*?<h3.*?披露时间：.*?<\/section><\/section><section class="reader-chapter positions"/)
  assert.match(html, /reader-chapter positions".*?<h4.*?<strong>合计市值12,300.00元。<\/strong>.*?<\/section><\/section><\/section><section class="reader-chapter"><h2/)
  assert.match(html, /<strong>数据边界。<\/strong>/)
})

test('正文与摘要支持紧贴中文的 ETF、百分比区间、斜杠和全角括号', async () => {
  const inputs = ['ETF（+2.68%）','+2.68%～+3.0%','+1.20%/-0.35%','上涨 2,943／下跌 2,380','-2.38%—-0.12%']
  const source = inputs.map(s=>'盘中**'+s+'**后').join('，')
  for (const html of [await render(parseReport(source,'复盘','a').body),await render(inlineText(source))]) {
    for (const item of inputs) assert.ok(html.includes('盘中<strong>'+item+'</strong>后'))
    assert.doesNotMatch(html,/\*\*/)
  }
  const code = '盘中**ETF（+2.68%）**后'
  const html = await render(inlineText('`'+code+'` [原文](https://example.org/a**23**b)'))
  assert.ok(html.includes('<code>'+code+'</code>'))
  assert.ok(html.includes('href="https://example.org/a**23**b"'))
})

test('无标准标题的旧版复盘保留编号目录，时间、结论和报价只在正文中显示', async () => {
  const src = ['12 月 25 日复盘','北京时间｜周五','核心结论','披露时间：08:30',
    '1. 持仓与复核','（二）板块','2.68%','P2｜日历风险'].map(s=>'**'+s+'**').join('\n')
  const view = parseReport(src,'复盘','rs')
  assert.deepEqual(view.chapters.map(c=>c.text),['1. 持仓与复核','（二）板块'])
  const html = await render(view.body)
  for (const phrase of ['北京时间｜周五','核心结论','披露时间：08:30','2.68%','P2｜日历风险']) {
    assert.ok(html.includes('<strong>'+phrase+'</strong>'))
  }
})

test('长表限制初始高度、可展开全部行且不截断正文', async () => {
  const table = count => '|名称|涨幅|\n|---|---|\n'+'|示例|+1.2%|\n'.repeat(count)
  const html = await render(parseReport(table(24)+'\n'+table(2)+'\n最后一段','表格','t').body)
  assert.equal(html.match(/<table>/g)?.length,2)
  assert.equal(html.match(/<tr>/g)?.length,28)
  assert.equal(html.match(/展开全部行/g)?.length,1)
  assert.match(html,/aria-label="报告表格，共 24 行"/)
  assert.match(html,/最后一段/)
})

test('全角负号、小数点和英文字母保留原字形，正文和摘要一致', async () => {
  const samples = ['－2.68%', '－２．６８％', 'ＥＴＦ（－０．５％）', '＋２％／－１％']
  const source = samples.map(s => '收盘**' + s + '**后').join('，')
  for (const html of [await render(parseReport(source,'复盘','f').body), await render(inlineText(source))]) {
    for (const s of samples) assert.ok(html.includes('收盘<strong>' + s + '</strong>后'))
    assert.doesNotMatch(html,/\*\*/)
  }
  const code = '收盘**－2.68%**后'
  const html = await render(inlineText('`' + code + '` [原文](https://example.org/a**23**b)'))
  assert.ok(html.includes('<code>'+code+'</code>'))
  assert.ok(html.includes('href="https://example.org/a**23**b"'))
})

test('旧报告目录识别全角编号和短标题，普通结论、报价和披露时间保留原有加粗', async () => {
  const titles = ['１．资金流向', '（２）次日观察', '风险提示', '板块轮动与资金偏好', '持仓与昨日判断']
  const prose = ['风险仍在','未确认反转','暂时不追高','先观察','继续跟踪','市场温度回升。','披露时间：16:00','持仓上涨２．６８％','Ｐ１｜预警']
  const src = ['收盘复盘', ...prose, ...titles].map(s=>'**'+s+'**').join('\n')
  const view = parseReport(src, '复盘', 'f')
  assert.deepEqual(view.chapters.map(c=>c.text),titles)
  const html = await render(view.body)
  for (const s of prose) assert.ok(html.includes('<strong>'+s+'</strong>'),s)
})

test('显式披露时间和结论不拆分章节，保留原有标题与连续跳转地址', async () => {
  const source = ['# 收盘复盘', '## 风险提示', '### 披露时间：12 月 24 日 16:00', '#### 今日结论｜等待确认', '## 附录'].join('\n')
  const view = parseReport(source, '复盘', 'f')
  assert.deepEqual(view.chapters.map(c=>[c.id,c.text]),[['f-1','风险提示'],['f-2','附录']])
  const html = await render(view.body)
  assert.ok(html.includes('<h3>披露时间：12 月 24 日 16:00</h3>'))
  assert.ok(html.includes('<h4>今日结论｜等待确认</h4>'))
})

test('旧版复盘短标题完整进目录，披露行和加粗结论保留在正文', async () => {
  const titles = ['市场概况','核心观点','资金追踪','重要公告','风险提醒','北向资金']
  const prose = ['市场概况良好','核心观点未变','继续追踪','披露时间｜18:20','风险仍在','北向资金回流']
  const source = titles.map((name,i) => '**'+name+'**\n**'+prose[i]+'**').join('\n')
  const view = parseReport(source,'复盘','legacy')
  assert.deepEqual(view.chapters.map(c=>c.text), titles)
  assert.equal(view.chapters[4].tone,'risk')
  const html = await render(view.body)
  for (const text of prose) assert.ok(html.includes('<strong>'+text+'</strong>'))
})

test('全角和半角竖线连接的涨跌幅按原字形加粗，保护代码和表格', async () => {
  const samples = ['－2.68%｜－3.21%','－２．６８％ | ＋１％']
  const source = samples.map(v=>'收盘**'+v+'**后').join('，')
  for (const html of [await render(inlineText(source)),await render(parseReport(source,'复盘','m').body)]) {
    for (const v of samples) assert.ok(html.includes('收盘<strong>'+v+'</strong>后'))
  }
  assert.ok((await render(inlineText('`'+source+'`'))).includes('<code>'+source+'</code>'))
  const html = await render(parseReport('|市场|变动|\n|---|---|\n|沪|收盘**－2.68%｜－3.21%**后|','复盘','t').body)
  assert.equal(html.match(/<td>/g)?.length,2)
  assert.match(html, /收盘<strong>－2.68%｜－3.21%<\/strong>后/)
})

test('混合目录保留独立加粗章节、竖线后的正文及标准标题，排除正文标签',async()=>{
  const source=['# 收盘复盘','','**市场概况**｜成交额回落。','','## 板块轮动','',
    '**核心结论：** 留意成交量。','','**资金流向**','详细信息。','','- **风险提示**','',
    '> **龙虎榜**','','**持仓** | 详见表格。','','### 核实情况','正文'].join('\n')
  const view=parseReport(source,'复盘','mixed')
  assert.deepEqual(view.chapters.map(c=>c.text),['市场概况','板块轮动','资金流向','持仓','核实情况'])
  const html=await render(view.body)
  assert.match(html,/<p>成交额回落。<\/p>/)
  assert.match(html,/<p>详见表格。<\/p>/)
  assert.match(html,/<strong>核心结论：<\/strong>/)
})

test('mixed punctuation chapters preserve prose, quote blocks, field labels and emphasis', async()=>{
  const source=['## 开盘','**市场概况。** 看 **成交量**。','**一、市场温度。** 变化。',
    '**资金流向：** 详见原文。','**龙虎榜**：正文。','','**数据边界。** 待核对。',
    '**披露时间：** 19:00','**示例 10 股。** 保留。','','> **我的持仓。** 引用。'].join('\n')
  const view=parseReport(source,'报告','r')
  assert.deepEqual(view.chapters.map(c=>c.text),['开盘','市场概况。','一、市场温度。','资金流向：','龙虎榜'])
  const body=await render(view.body)
  assert.match(body,/<strong>成交量<\/strong>/)
  assert.match(body,/<strong>数据边界。<\/strong>/)
  assert.match(body,/<p>正文。/)
})

test('旧式章节和正文紧贴时识别句号和冒号，保留代码、链接、引文与正文', async()=>{
  const src=['## 复盘要点','','**市场温度。**正文','**资金流向：**详见[原文](https://example.org/a)',
    '**（三）龙虎榜。**成交 **20 元**。','','**披露时间：** 19:20','','> **市场概况。**引文',
    '', '`**资金流向：**字面量`','','~~~','**市场温度。**代码','~~~'].join('\n')
  const result=parseReport(src,'旧版报告','dec')
  assert.deepEqual(result.chapters.map(c=>c.text),['复盘要点','市场温度。','资金流向：','（三）龙虎榜。'])
  const html=await render(result.body)
  assert.match(html,/<p>正文/)
  assert.match(html,/详见<a href="https:\/\/example.org\/a"/)
  assert.match(html,/<code>\*\*资金流向：\*\*字面量<\/code>/)
  assert.match(html,/\*\*市场温度。\*\*代码/)
  assert.doesNotMatch(html,/\*\*市场温度。\*\*正文/)
})

test('旧版资金和板块小标题允许与加粗正文相邻',async()=>{
  const parsed=parseReport('**北向资金。**上证\n\n**板块表现。**正文\n\n**市场温度。****上证**走势','测试','x')
  const html=await render(parsed.body)
  assert.deepEqual(parsed.chapters.map(c=>c.text),['北向资金。','板块表现。','市场温度。'])
  assert.match(html,/<strong>上证<\/strong>走势/)
  assert.doesNotMatch(html,/\*\*/)
})
