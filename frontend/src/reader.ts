import MarkdownIt, { type Token } from 'markdown-it'
import { defineComponent, h, ref, type VNode, type VNodeArrayChildren } from 'vue'
import { webUrl } from './reportFields.ts'

const md = new MarkdownIt({ html: false, breaks: true, linkify: true, maxNesting: 32 })
md.linkify.set({ fuzzyLink: false, fuzzyEmail: false })

function legacySection(key:string) {
  const title = key.replace(/^(?:[一二三四五六七八九十百\d]{1,3}[、.]|\([一二三四五六七八九十百\d]{1,3}\))\s*/, '').replace(/[。:]$/, '').trim()
  return /^(?:市场温度|市场概况|市场情绪|板块轮动|板块表现|资金流向|北向资金|南向资金|龙虎榜|你的持仓|我的持仓|明日观察|重要公告|风险提示)$/.test(title)
}

// CommonMark will not close a bold span after Chinese punctuation if the
// body follows immediately. Only pair known short labels at line starts.
// Code spans, escapes, links and nested emphasis are left to MarkdownIt.
md.inline.ruler.before('emphasis','legacy-section',(state,silent)=>{
  const {src,pos,posMax}=state
  if (silent || (pos && src[pos-1]!=='\n') || !src.startsWith('**',pos)) return false
  const match=/^\*\*([^*\r\n]{1,31}[。:：])\*\*(?=[^\s*]|\*\*[^\s*])/.exec(src.slice(pos,Math.min(posMax,pos+39)))
  if (!match || !legacySection(match[1].normalize('NFKC'))) return false
  state.push('strong_open','strong',1)
  state.push('text','',0).content=match[1]
  state.push('strong_close','strong',-1)
  state.pos=pos+match[0].length
  return true
})

// Punctuation at a Han boundary can prevent CommonMark from pairing the
// delimiters. Recognize bounded quote expressions, leaving nested markup,
// escapes, URLs, code and the original copy/export text with the parser.
md.inline.ruler.before('emphasis', 'han-amount', (state, silent) => {
  const { src, pos, posMax } = state
  if (silent || !src.startsWith('**', pos) || src[pos - 1] === '*') return false
  const match = /^\*\*([\p{Script=Han}a-zA-Zａ-ｚＡ-Ｚ\d０-９.．,，+＋−－%％¥￥()（）\/／~～–—±→、·：:|｜ -]{1,96})\*\*(?!\*)/u.exec(src.slice(pos, Math.min(posMax, pos + 101)))
  if (!match || match[1].trim() !== match[1] || !/[\d０-９]/.test(match[1]) || /[:：][\/／]{2}/.test(match[1])) return false
  const end = pos + match[0].length
  if (!/\p{Script=Han}/u.test(src[pos - 1] || '') && !/\p{Script=Han}/u.test(src[end] || '')) return false
  state.push('strong_open', 'strong', 1)
  state.push('text', '', 0).content = match[1]
  state.push('strong_close', 'strong', -1)
  state.pos = end
  return true
})

const allowed = new Set(['p', 'strong', 'em', 's', 'blockquote', 'ol', 'ul', 'li',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'])

function linkProps(url: string) {
  return { href: url, target: '_blank', rel: 'noopener noreferrer nofollow', referrerpolicy: 'no-referrer' }
}

const LongTable = defineComponent({
  props: { rows: { type: Number, required: true } },
  setup(props, { slots }) {
    const expanded = ref(false)
    return () => h('div', { class: 'reader-long' }, [
      h('div', { class: 'reader-table-tools' }, [
        h('span', '共 ' + props.rows + ' 行'),
        h('button', { type: 'button', 'aria-expanded': expanded.value,
          onClick: () => { expanded.value = !expanded.value } },
        expanded.value ? '收起长表' : '展开全部行')
      ]),
      h('div', { class: ['reader-table', { bounded: !expanded.value }],
        tabindex: 0, role: 'region', 'aria-label': '报告表格，共 ' + props.rows + ' 行' }, slots.default?.())
    ])
  }
})

function tableView(el: VNode, map: Token['map']) {
  const rows = map ? map[1] - map[0] - 2 : 0 // Exclude the header and separator.
  return rows > 10
    ? h(LongTable, { rows }, { default: () => el })
    : h('div', { class: 'reader-table', tabindex: 0, role: 'region', 'aria-label': '报告表格' }, [el])
}

// Render a closed set of Markdown nodes as Vue children. Neither raw HTML nor
// arbitrary token attributes enter the DOM, including for archived imports.
function nodes(tokens: Token[]): VNodeArrayChildren {
  type Frame = { open?: Token; children: VNodeArrayChildren }
  const stack: Frame[] = [{ children: [] }]
  for (const token of tokens) {
    const out = stack[stack.length - 1].children
    if (token.nesting === 1) {
      stack.push({ open: token, children: [] })
    } else if (token.nesting === -1) {
      const { open, children } = stack.pop()!
      const parent = stack[stack.length - 1].children
      const tag = open!.tag
      if (tag === 'a') {
        const url = webUrl(open!.attrGet('href'))
        parent.push(url ? h('a', linkProps(url), children) : children)
      } else if (open!.hidden || !allowed.has(tag)) {
        parent.push(children)
      } else {
        const start = tag === 'ol' && open!.attrGet('start')
        const el = h(tag, start ? { start: Number(start) } : {}, children)
        parent.push(tag === 'table' ? tableView(el, open!.map) : el)
      }
    } else if (token.type === 'inline') out.push(nodes(token.children || []))
    else if (token.type === 'hardbreak' || token.type === 'softbreak') out.push(h('br'))
    else if (token.type === 'hr') out.push(h('hr'))
    else if (token.type === 'code_inline') out.push(h('code', token.content))
    else if (token.type === 'fence' || token.type === 'code_block') out.push(h('pre', [h('code', token.content)]))
    else if (token.type === 'image') {
      const url = webUrl(token.attrGet('src'))
      const label = token.content || '查看图片'
      out.push(url ? h('a', linkProps(url), label) : label)
    } else out.push(token.content)
  }
  return stack[0].children
}

function plain(tokens: Token[]) {
  return tokens.map(t => t.tag === 'br' ? ' ' : t.content).join('').trim()
}

// Normalize only the classifier input. Keep the actual heading, values and
// exported source exactly as supplied by the report author.
function detailHeading(text: string) {
  return /^(?:北京时间|披露时间|公告时间|发布时间|生成时间|数据截至|数据来源|今日结论|核心结论|对原判断的影响|维持原判断)\s*(?:[:|]|[0-9])/.test(text)
}

function sectionLabel(text: string) {
  const numbered = /^(?:[一二三四五六七八九十百]{1,3}[、.]|\d{1,2}(?:、|\.(?!\d))|\([一二三四五六七八九十百\d]{1,3}\))\s*\S/.test(text)
  if (numbered) return true
  // A bold conclusion ("风险仍在", "明天不追高") is not a chapter.
  // Short nominal labels may carry a subtitle after a separator.
  const lead = text.split(/[|,]/,1)[0].replace(/[。:]$/, '').trim()
  if (/^(?:先|只需|仍需|暂时|暂不|继续|不再|建议|维持|还有待)/.test(lead)) return false
  const subject = lead.split(/[与和及、]/,1)[0]
  return /^(?:你的|我的|当前|明日|今日|盘后|市场|个股)?(?:持仓|仓位|风险|风险提醒|市场温度|市场概况|核心观点|重要公告|大盘|龙虎榜|资金流向|北向资金|南向资金|板块|盘后重点|明日观察|观察池|投资组合|预警|止损|警示|数据边界|附录|摘要|正文|展望|附注|涨跌停|资金面|消息面)$/.test(subject)
    || /^[\p{Script=Han}A-Za-z]{0,12}(?:复盘|提示|跟踪|追踪|观察|回顾|要点|表现|明细|汇总|轮动|情绪|分析|总结|回测|概览|总览|计划|策略|日历|说明|附录|清单|对照|来源|变化|验证|解读)$/u.test(subject)
}

// Mixed outlines allow standalone nominal headings and explicit title separators.
// Keep inline field labels in the body when the document already has headings.
function legacyMark(line: Token[], first: boolean, structured: boolean) {
  const start = line.findIndex(t => t.type !== 'text' || t.content.trim())
  if (line[start]?.type !== 'strong_open') return
  const end = line.findIndex(t => t.type === 'strong_close' && t.level === 0)
  if (end < 0) return
  const label = line.slice(start + 1, end)
  const text = plain(label)
  if (!text || label.some(t => t.type.endsWith('break'))) return
  const rest = line.slice(end + 1)
  const standalone = rest.every(t => t.type === 'text' && !t.content.trim())
  const key = text.normalize('NFKC')
  if (detailHeading(key) || /^(?:北京时间|披露时间|发布时间|生成时间|数据截至|今日结论|核心结论|对原判断的影响|维持原判断|P\d+\s*\|)/.test(key)) return
  if (first && standalone && /复盘|简报|分析|日报|周报|月报/.test(key)
    && key.length <= 80 && !/[:。!?]/.test(key)) return { label, level: 1, rest: [] }
  if (key.length > 32 || !sectionLabel(key)) return
  const separated = rest[0]?.type === 'text' && /^\s*[|｜]/.test(rest[0].content)
  if (structured && !standalone && !separated) {
    // Restrict inline legacy chapters inside a structured article to familiar headings.
    if (!legacySection(key)) return
  }
  if (/[:。!?;]/.test(key.slice(0, -1)) || /[\d,.]+\s*(?:%|元|股|份|万|亿)|披露时间|合计市值/.test(key)) return
  if (!standalone && !/[。:：]$/.test(text)) {
    if (rest[0]?.type !== 'text' || !/^\s*[：:|｜]/.test(rest[0].content)) return
    rest[0].content = rest[0].content.replace(/^\s*[：:|｜]\s*/, '')
  }
  return { label, level: 2, rest: standalone ? [] : rest }
}

type Part = { label?: Token[]; level: number; rest: Token[] }

function legacyParagraph(children: Token[], first: boolean, structured: boolean) {
  const parts: Part[] = []
  let start = 0
  for (let i = 0; i <= children.length; i++) {
    if (i < children.length && (children[i].level !== 0 || !children[i].type.endsWith('break'))) continue
    const line = children.slice(start, i)
    const mark = legacyMark(line, first && !start, structured)
    if (mark) parts.push(mark)
    else {
      const part = parts.at(-1)
      if (!part) parts.push({ level: 0, rest: line })
      else {
        if (part.rest.length) part.rest.push(children[start - 1])
        part.rest.push(...line)
      }
    }
    start = i + 1
  }
  return parts
}

export type Chapter = { id: string; text: string; level: number; tone: string }
export type ReportView = { title: string; headline?: VNodeArrayChildren; chapters: Chapter[]; body: VNode[]; raw?: boolean }

export function parseReport(source: string, title: string, prefix: string): ReportView {
  const fallback = { title, chapters: [], body: [], raw: true }
  if (source.length > 256_000) return fallback
  try {
    const tokens = md.parse(source, {})
    if (tokens.reduce((sum, token) => sum + 1 + (token.children?.length || 0), 0) > 30_000) return fallback
    const view: ReportView = { title, chapters: [], body: [] }
    const structured = tokens.some((t, i) => t.level === 0 && t.type === 'heading_open'
      && (i > 0 || t.tag !== 'h1') && !detailHeading(plain(tokens[i + 1]?.children || []).normalize('NFKC')))
    const stack: { level: number; tone: string; content: VNodeArrayChildren }[] = []
    let pending: Token[] = []
    function add(children: VNodeArrayChildren) {
      const parent = stack.at(-1)
      if (parent) parent.content.push(...children)
      else view.body.push(h('section', { class: 'reader-chapter' }, children))
    }
    function flush() {
      if (pending.length) add(nodes(pending))
      pending = []
    }
    function section(label: Token[], level: number, first: boolean) {
      const text = plain(label)
      if (first && level === 1) {
        view.title = text
        view.headline = nodes(label)
        return
      }
      while (stack.length && stack.at(-1)!.level >= level) stack.pop()
      const parent = stack.at(-1)
      const tone = /风险|预警|止损|警示/.test(text) ? 'risk' : /持仓|仓位|投资组合/.test(text) ? 'positions' : ''
      const id = prefix + '-' + (view.chapters.length + 1)
      view.chapters.push({ id, text, level, tone })
      const content: VNodeArrayChildren = [h('h' + Math.max(2, level), { id, tabindex: -1 }, nodes(label))]
      const block = h('section', { class: ['reader-chapter', tone !== parent?.tone && tone] }, content)
      if (parent) parent.content.push(block)
      else view.body.push(block)
      stack.push({ level, tone: tone || parent?.tone || '', content })
    }
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i]
      const inline = tokens[i + 1]?.children
      if (token.level === 0 && token.type === 'heading_open' && inline && plain(inline)) {
        flush()
        // Keep explicit timestamp and disclosure headings visible in situ.
        // They should not split the surrounding chapter or occupy a TOC slot.
        if (detailHeading(plain(inline).normalize('NFKC'))) add([h(token.tag, nodes(inline))])
        else section(inline, Number(token.tag[1]), i === 0)
      } else if (token.level === 0 && token.type === 'paragraph_open' && inline
        && inline.some(t => t.type === 'strong_open')) {
        flush()
        for (const part of legacyParagraph(inline, i === 0, structured)) {
          if (part.label) section(part.label, part.level, i === 0)
          if (part.rest.length) add([h('p', nodes(part.rest))])
        }
      } else {
        pending.push(token)
        continue
      }
      i += 2
    }
    flush()
    return view.body.length || view.headline ? view : fallback
  } catch {
    return fallback
  }
}

export function inlineText(text: string) {
  if (text.length > 8000) return [text]
  try { return nodes(md.parseInline(text, {})) } catch { return [text] }
}
