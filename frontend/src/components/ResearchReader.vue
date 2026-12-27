<script setup lang="ts">
import { computed, h, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { inlineText, parseReport } from '../reader'

const props = defineProps<{ source: string; title: string; summary?: string; archive?: string }>()
const prefix = 'article-' + useId()
const view = computed(() => parseReport(props.source, props.title, prefix))
const Headline = () => h('h1', view.value.headline || view.value.title)
const Summary = () => h('div', { class: 'reader-summary' }, inlineText(props.summary || ''))
const Body = () => h('div', { class: 'reader-body' }, view.value.body)
const full = ref(false), original = ref(false), notice = ref('')
const frame = ref<HTMLElement>(), toggle = ref<HTMLButtonElement>(), raw = ref<HTMLTextAreaElement>()
const index = ref<HTMLElement>()
const collapsed = ref(false), active = ref('')
const preview = computed(() => original.value || view.value.raw)
const percent=ref(0),resumeAt=ref(0)
const marker=computed(()=>props.archive?'fd.reading.'+props.archive+'.'+props.source.length:'')
const toolsEl=ref<HTMLElement>()
function remember(fraction:number){
  if(!marker.value)return
  try{sessionStorage.setItem(marker.value,String(fraction))}catch{/* Reading still works without storage. */}
}
watch(marker,key=>{
  percent.value=resumeAt.value=0
  try{
    const value=Number(key&&sessionStorage.getItem(key))
    if(value>0&&value<=1)resumeAt.value=value
  }catch{/* Storage can be blocked. */}
},{immediate:true})
function topOffset(){
  return full.value?0:document.querySelector('.toolbar')?.getBoundingClientRect().height??0
}
function geometry(){
  const article=frame.value?.querySelector('article')
  if(!article||!toolsEl.value)return
  const r=article.getBoundingClientRect(),top=topOffset()+toolsEl.value.offsetHeight
  const height=full.value?frame.value!.clientHeight:window.innerHeight
  return {r,top,height,span:Math.max(1,r.height-height+top)}
}
function restorePosition(fraction:number){
  const geo=geometry()
  if(!geo)return
  const host=full.value?frame.value:window
  host?.scrollBy({top:geo.r.top-geo.top+geo.span*fraction})
}
watch([frame,preview,view],([el,raw],_,cleanup)=>{
  if(!el||raw)return
  const host=full.value?el:window
  let schedule=0
  function update(){
    schedule=0
    const geo=geometry()
    if(!geo||!el)return
    const {r,top,height,span}=geo
    const offset=topOffset()
    el.style.setProperty('--reader-top',offset+'px')
    el.style.setProperty('--reader-gap',(top+10)+'px')
    const fraction=Math.max(0,Math.min(1,(top-r.top)/span))
    percent.value=Math.round(100*fraction)
    if(r.top<top-10&&r.bottom>top&&r.height>height-top){
      remember(fraction)
      if(fraction>0&&r.bottom<=height)resumeAt.value=0
    }
  }
  const track=()=>{if(!schedule)schedule=requestAnimationFrame(update)}
  const observer=new ResizeObserver(track)
  if(toolsEl.value)observer.observe(toolsEl.value)
  const bar=document.querySelector('.toolbar')
  if(bar)observer.observe(bar)
  host.addEventListener('scroll',track,{passive:true})
  window.addEventListener('resize',track)
  track()
  cleanup(()=>{observer.disconnect();cancelAnimationFrame(schedule);host.removeEventListener('scroll',track);window.removeEventListener('resize',track)})
},{flush:'post'})
let overflow = ''
let generation = 0
let selected: { element: HTMLElement; top: number } | undefined

const query=ref(''), at=ref(-1), total=ref(0)
import {searchRanges} from '../readerSearch'
let hits:Range[]=[]
const registry=(globalThis.CSS as unknown as {highlights?:Map<string,unknown>})?.highlights
const Mark=(globalThis as unknown as {Highlight?:new(...ranges:Range[])=>unknown}).Highlight
const findName='fd-find-'+prefix,currentName='fd-active-'+prefix
let sheet:HTMLStyleElement|undefined
function clearMarks(){
  registry?.delete(findName);registry?.delete(currentName)
  sheet?.remove();sheet=undefined
  hits=[]
}
function reveal(){
  const hit=hits[at.value]
  if(!hit)return
  if(registry&&Mark)registry.set(currentName,new Mark(hit))
  else {
    const selection=window.getSelection()
    selection?.removeAllRanges();selection?.addRange(hit)
  }
  const rect=hit.getBoundingClientRect()
  const host=full.value?frame.value:window
  if(!host)return
  const bottom=host instanceof HTMLElement?host.clientHeight:window.innerHeight
  const middle=(bottom+(geometry()?.top??0))/2
  host.scrollBy({top:rect.top+rect.height/2-middle})
}
function search(step=1){
  if(!hits.length)return
  at.value=at.value<0?(step>0?0:hits.length-1):(at.value+step+hits.length)%hits.length
  reveal()
}
watch([query,view,()=>props.summary],()=>{at.value=-1})
watch([query,view,()=>props.summary,preview,frame],()=>{
  clearMarks()
  const article=frame.value?.querySelector('article')
  if(article&&!preview.value&&query.value.trim())hits=searchRanges(article,query.value.trim())
  total.value=hits.length
  if(!hits.length)return
  if(registry&&Mark){
    sheet=document.createElement('style')
    sheet.textContent='::highlight('+findName+'){background:#ffe58c;color:#212121}::highlight('+currentName+'){background:#f88331;color:#171717}'
    document.head.append(sheet)
    registry.set(findName,new Mark(...hits.slice(0,2000)))
  }
},{flush:'post'})
function continueReading(id:string){
  if(!frame.value||preview.value)return
  if(hits[at.value])reveal()
  else if(id)frame.value.querySelector<HTMLElement>('[id="'+id+'"]')?.scrollIntoView({block:'start'})
}
function close(resume=true) {
  if (!full.value) return
  const id=active.value
  full.value = false
  document.body.style.overflow = overflow
  nextTick(() => {toggle.value?.focus({ preventScroll: true });if(resume&&frame.value?.isConnected)continueReading(id)})
}
async function fullscreen() {
  if (full.value) return close()
  const id=active.value
  overflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  full.value = true
  await nextTick()
  if (!full.value || !frame.value) return
  const dialog = frame.value as HTMLDialogElement
  if (dialog.showModal) dialog.showModal()
  else dialog.setAttribute('open', '')
  toggle.value?.focus()
  continueReading(id)
}
onBeforeUnmount(() => { generation++; clearMarks(); close(false) })
watch(() => [props.source, props.title, props.archive], () => {
  generation++
  close(false)
  collapsed.value = false
  active.value = ''
  original.value = false
  notice.value = ''
})

// Rebind after a document or dialog switch. The regular reader scrolls with
// the window, while the fullscreen dialog has its own scroll container.
watch([frame, view, preview], ([el, report, sourceMode], _, cleanup) => {
  if (!el || sourceMode || !report.chapters.length) return
  const headings = Array.from(el.querySelectorAll<HTMLElement>('.reader-body [id]'))
  if (!headings.length) return
  const host = full.value ? el : window
  let scheduled = 0
  function update() {
    scheduled = 0
    // Near the document end the clicked heading may not reach the top.
    if (selected && selected.element.getBoundingClientRect().top === selected.top) return
    selected = undefined
    const cutoff = (parseFloat(getComputedStyle(headings[0]).scrollMarginTop) || 0) + 2
    let lo = 0, hi = headings.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (headings[mid].getBoundingClientRect().top <= cutoff) lo = mid + 1
      else hi = mid
    }
    active.value = headings[Math.max(0, lo - 1)].id
  }
  function schedule() {
    if (!scheduled) scheduled = requestAnimationFrame(update)
  }
  schedule()
  host.addEventListener('scroll', schedule, { passive: true })
  window.addEventListener('resize', schedule)
  cleanup(() => {
    host.removeEventListener('scroll', schedule)
    window.removeEventListener('resize', schedule)
    cancelAnimationFrame(scheduled)
    selected = undefined
  })
}, { flush: 'post' })

// Keep the highlighted button visible without scrolling the article itself.
watch([active, index, collapsed], () => {
  const box = index.value
  const button = box?.querySelector<HTMLElement>('[aria-current]')
  if (!box || !button || !box.clientHeight) return
  const delta = button.offsetTop - box.scrollTop
  if (delta < 0) box.scrollTop = button.offsetTop
  else if (delta + button.offsetHeight > box.clientHeight) box.scrollTop += delta + button.offsetHeight - box.clientHeight
}, { flush: 'post' })

function jump(id: string) {
  if (!id) return
  const target = document.getElementById(id)
  if (!target) return
  active.value = id
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'start' })
  selected = { element: target, top: target.getBoundingClientRect().top }
}
async function copy() {
  const seq = generation
  try {
    await navigator.clipboard.writeText(props.source)
    if (seq === generation) notice.value = '已复制 Markdown 原文'
  } catch {
    if (seq !== generation) return
    original.value = true
    notice.value = '已选中原文，请使用系统复制功能'
    await nextTick()
    raw.value?.focus()
    raw.value?.select()
  }
}
function download() {
  const name = (props.archive || view.value.title).replace(/[^\p{L}\p{N}._-]+/gu, '-').slice(0, 90)
  const a = document.createElement('a')
  const url = URL.createObjectURL(new Blob([props.source], { type: 'text/markdown;charset=utf-8' }))
  a.href = url
  a.download = 'FinanceDesk-' + name + '.md'
  try { a.click() } finally { setTimeout(() => URL.revokeObjectURL(url), 1000) }
}
</script>

<template>
  <component :is="full ? 'dialog' : 'div'" ref="frame" class="research-reader"
    :aria-label="view.title" @close="close()" @keydown.esc="close()">
    <div ref="toolsEl" class="reader-tools">
      <template v-if="!preview">
        <span class="small">进度 {{percent}}%</span>
        <button type="button" v-if="resumeAt" @click="restorePosition(resumeAt);resumeAt=0">续读 {{Math.round(100*resumeAt)}}%</button>
      </template>
      <span class="reader-meta">{{ archive || title }}</span>
      <button v-if="!preview && view.chapters.length" type="button" class="reader-fold"
        :aria-controls="prefix + '-index'" :aria-expanded="!collapsed" @click="collapsed = !collapsed">
        {{ collapsed ? '展开目录' : '收起目录' }}
      </button>
      <template v-if="!preview">
        <input type="search" v-model="query" aria-label="搜索正文" placeholder="搜索正文" @keydown.enter.prevent="search($event.shiftKey?-1:1)">
        <button type="button" :disabled="!query.trim()" @click="search(-1)">上一处</button>
        <button type="button" :disabled="!query.trim()" @click="search()">下一处</button>
        <span v-if="query" role="status">{{at+1}} / {{total}} 处{{total>2000?"（高亮前 2000 处）":""}}</span>
      </template>
      <button v-if="!view.raw" type="button" @click="original = !original; notice = ''">{{ original ? '返回阅读' : '查看原文' }}</button>
      <button type="button" @click="copy">复制全文</button>
      <button type="button" @click="download">导出 Markdown</button>
      <button ref="toggle" type="button" class="reader-expand" @click="fullscreen">{{ full ? '退出全屏' : '全屏阅读' }}</button>
      <span v-if="notice" class="reader-note" role="status">{{ notice }}</span>
    </div>
    <div class="reader-layout" :class="{ 'with-index': !preview && view.chapters.length && !collapsed }">
      <div v-if="!preview && view.chapters.length" v-show="!collapsed" ref="index" :id="prefix + '-index'"
        class="reader-index" role="navigation" aria-label="报告目录">
        <strong>报告目录</strong>
        <button v-for="item in view.chapters" :key="item.id" type="button" :class="{ sub: item.level > 2 }"
          :aria-current="item.id === active ? 'location' : undefined" @click="jump(item.id)">{{ item.text }}</button>
      </div>
      <article>
        <Headline />
        <Summary v-if="summary" />
        <select v-if="!preview && view.chapters.length" aria-label="跳转到章节" class="reader-jump"
          @change="jump(($event.target as HTMLSelectElement).value); ($event.target as HTMLSelectElement).selectedIndex = 0">
          <option value="">报告目录 · 快速跳转</option>
          <option v-for="item in view.chapters" :key="item.id" :value="item.id">{{ item.id === active ? '当前 · ' : '' }}{{ item.text }}</option>
        </select>
        <template v-if="preview">
          <p v-if="view.raw" class="muted">正文较长或格式复杂，已切换到原文阅读。</p>
          <textarea ref="raw" aria-label="Markdown 原文" readonly :value="source" spellcheck="false"/>
        </template>
        <Body v-else/>
      </article>
    </div>
  </component>
</template>

<style>
.research-reader{color:var(--text);background:var(--panel);min-width:0;overflow-wrap:anywhere}
dialog.research-reader{position:fixed;inset:0;width:100%;height:100%;height:100dvh;max-width:none;max-height:none;border:0;margin:0;padding:0 clamp(12px,4vw,64px) 50px;overflow:auto;overscroll-behavior:contain}
.reader-tools,.reader-layout{max-width:1140px;margin:auto}
.reader-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 0;background:var(--panel);border-block:1px solid var(--border)}
.reader-tools{position:sticky;top:var(--reader-top,58px);z-index:5;max-height:40dvh;overflow:auto}
dialog .reader-tools{top:0;z-index:2}
.reader-meta{color:var(--muted);margin-right:auto;font-size:13px}
.research-reader :is(button,select,textarea){border:1px solid var(--border);border-radius:6px;padding:6px 10px;background:var(--panel);color:var(--text)}
.research-reader button:hover,.research-reader .reader-expand{color:var(--accent);border-color:var(--accent)}
.reader-note{flex-basis:100%;color:var(--accent)}
.reader-layout{margin-block:24px;display:grid;gap:32px;justify-content:center;grid-template-columns:minmax(0,860px)}
.reader-layout.with-index{grid-template-columns:minmax(150px,21%) minmax(0,860px)}
.reader-index{position:sticky;top:var(--reader-gap,108px);align-self:start;max-height:calc(100vh - var(--reader-gap,108px) - 22px);overflow:auto;padding-right:14px;border-right:1px solid var(--border)}
.reader-index strong{display:block;padding:4px 9px 10px;color:var(--muted);font-size:13px}
.reader-index button{display:block;border:0;width:100%;text-align:left;line-height:1.55;margin-bottom:4px}
.reader-index button:hover{background:var(--bg)}
.reader-index button[aria-current]{color:var(--accent);background:var(--bg);font-weight:700;box-shadow:inset 3px 0 var(--accent)}
.reader-index button.sub{padding-left:24px;font-size:13px}
.reader-jump{display:none}
.reader-layout article{min-width:0;font-size:16px;line-height:1.9;letter-spacing:.01em}
.reader-layout :is(h1,h2,h3,h4,h5,h6){margin:0 0 .65em;line-height:1.5;text-wrap:pretty;scroll-margin-top:var(--reader-gap,120px)}
.reader-layout h1{font-size:clamp(21px,2vw,28px);letter-spacing:.015em}
.reader-layout h2{font-size:20px}
.reader-layout h3{font-size:18px}
.reader-summary{border-left:3px solid var(--accent);padding:12px 18px;margin:18px 0;background:var(--bg);border-radius:0 7px 7px 0}
.reader-chapter{margin:24px 0}
.reader-chapter:is(.positions,.risk){border:1px solid var(--border);border-left:4px solid var(--accent);border-radius:8px;padding:16px 20px}
.reader-chapter.risk{border-left-color:#d99532;background:color-mix(in srgb,#dc9426 6%,var(--panel))}
.reader-chapter>:first-child{margin-top:0}
.reader-chapter>:last-child{margin-bottom:0}
.reader-chapter :is(ul,ol){padding-left:1.6em}
.reader-chapter li+li{margin-top:.6em}
.reader-chapter blockquote{border-left:3px solid var(--border);color:var(--muted);padding-left:1em;margin:1em 0}
.reader-chapter hr{border:0;border-top:1px solid var(--border);margin:1.8em 0}
.reader-chapter code{font-size:.92em;padding:.1em .3em;border-radius:4px;background:var(--bg)}
.reader-chapter pre,.research-reader textarea{background:var(--bg);white-space:pre-wrap;padding:16px;line-height:1.7}
.research-reader textarea{display:block;resize:vertical;width:100%;height:60vh;font:14px/1.8 monospace}
.reader-table{max-width:100%;overflow:auto;overscroll-behavior-x:contain;font-size:14px;scroll-padding-top:48px}
.reader-table.bounded{max-height:max(220px,58vh)}
.reader-table:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.reader-table-tools{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 0;color:var(--muted);font-size:13px}
.reader-table-tools button{padding:3px 9px}
.reader-table th{white-space:normal;min-width:100px}
.reader-table.bounded th{position:sticky;top:0;z-index:1;box-shadow:0 1px var(--border)}
.reader-table tbody tr:is(:hover,:focus-within){background:var(--bg)}
.reader-table td{min-width:100px}
.research-reader a{color:var(--accent);text-underline-offset:3px;text-decoration:underline}
@media(max-width:960px){
  .reader-layout.with-index{grid-template-columns:minmax(0,860px)}
  .reader-index,.reader-fold{display:none}
  .reader-jump{display:block;width:100%;font:inherit;font-size:14px;min-height:42px}
  .reader-meta{flex-basis:100%}
  .reader-tools{gap:5px}
  .reader-tools button{min-height:40px;flex:auto;padding:6px;font-size:13px}
  .reader-layout article{font-size:15px}
  .reader-chapter:is(.positions,.risk){padding:12px}
  .reader-layout :is(h1,h2,h3,h4,h5,h6){scroll-margin-top:var(--reader-gap,190px)}
}
</style>
