import MarkdownIt, { type Token } from 'markdown-it'
import { h, type VNode, type VNodeArrayChildren } from 'vue'
import { webUrl } from './reportFields.ts'

const md = new MarkdownIt({ html: false, breaks: true, linkify: true, maxNesting: 32 })
md.linkify.set({ fuzzyLink: false, fuzzyEmail: false })
const allowed = new Set(['p', 'strong', 'em', 's', 'blockquote', 'ol', 'ul', 'li',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'])

function linkProps(url: string) {
  return { href: url, target: '_blank', rel: 'noopener noreferrer nofollow', referrerpolicy: 'no-referrer' }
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
        parent.push(tag === 'table' ? h('div', { class: 'reader-table', tabindex: 0 }, [el]) : el)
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

// Older reports use a bold line, or a short bold label followed by a sentence.
// Limit this convention to top-level paragraphs, never bullets or table cells.
function heading(block: Token, inline: Token) {
  const children = inline.children || []
  if (block.type === 'heading_open') return { label: children, level: Number(block.tag[1]), rest: [] }
  const first = children.findIndex(t => t.type !== 'text' || t.content.trim())
  if (children[first]?.type !== 'strong_open') return
  const end = children.findIndex(t => t.type === 'strong_close' && t.level === children[first].level)
  if (end < 0) return
  const label = children.slice(first + 1, end)
  const text = plain(label)
  if (!text || text.length > 120 || label.some(t => t.type.endsWith('break'))) return
  const next = children.findIndex((t, i) => i > end && (t.type !== 'text' || t.content.trim()))
  const breakLine = next >= 0 && children[next].type.endsWith('break')
  if (next >= 0 && !breakLine && !(text.length <= 16 && /[。:：]$/.test(text))) return
  return { label, level: 2, rest: next < 0 ? [] : children.slice(next + Number(breakLine)) }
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
    let chapter: Chapter | undefined
    let pending: Token[] = []
    let content: VNodeArrayChildren = []
    function flush() {
      if (!pending.length && !content.length) return
      view.body.push(h('section', { class: ['reader-chapter', chapter?.tone] }, [...content, ...nodes(pending)]))
      pending = []
      content = []
    }
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i]
      const mark = token.level === 0 && ['paragraph_open', 'heading_open'].includes(token.type)
        ? heading(token, tokens[i + 1]) : undefined
      const text = mark && plain(mark.label)
      if (!mark || !text) {
        pending.push(token)
        continue
      }
      flush()
      const tone = /风险|预警|止损|警示/.test(text) ? 'risk' : /持仓|仓位|投资组合/.test(text) ? 'positions' : ''
      const boldTitle = token.type === 'paragraph_open' && !mark.rest.length && (!tone || /复盘|简报|分析/.test(text))
      if (i === 0 && (mark.level === 1 || boldTitle)) {
        view.title = text
        view.headline = nodes(mark.label)
      } else {
        const id = prefix + '-' + (view.chapters.length + 1)
        chapter = { id, text, level: mark.level, tone }
        view.chapters.push(chapter)
        content.push(h('h' + Math.max(2, mark.level), { id, tabindex: -1 }, nodes(mark.label)))
      }
      if (mark.rest.length) content.push(h('p', nodes(mark.rest)))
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
