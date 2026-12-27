<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, triggerRef, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, ApiError, type ReportIndex, type ReportQuality, type Receipt } from '../api'
import { sessions, sessionTitle, type MarketSession } from '../marketSessions'
import { beijingToday } from '../portfolio'
import { fieldLabel } from '../sections'
import { reasonLabels } from '../qualityHints'
import { verifiedTrend, metrics, metricCoverage, metricText, matchesCoverage, moduleCoverage, verificationCoverage, percentage, scan, summarize,
  type Finding, type Inventory, type ReportKey, type Scan } from '../recheck'
import {qualityNote} from '../archiveReview'
import BatchRepair from './BatchRepair.vue'
import ReportImport from './ReportImport.vue'
import QualityDetails from './ReportQuality.vue'

const props = defineProps<{ governance: boolean;target?:ReportKey }>()
const emit = defineEmits<{ changed:[]; open: [day: string, version: number, session: MarketSession] }>()
const start = ref(props.target?.trade_date??''), end = ref(start.value), kind = ref<string>(props.target?.report_type??'all')
const size = ref(10), page = ref(0)
let pendingTarget=props.target
const today = ref(beijingToday())
const index = shallowRef<Inventory>()
const checked = shallowRef(new Map<number, Finding>())
const filter = ref(''), issuePage = ref(0)
const busy = ref<'index'|'scan'|'detail'|''>(''), error = ref('')
const task = ref<Scan>()
const detail = shallowRef<{offset:number; quality:ReportQuality}>()
const metricName = { market_indices: '指数', sector_rankings: '板块', closes: '收盘价' }
const scope = computed(() => [
  kind.value === 'all' ? '全部时段' : sessionTitle(kind.value),
  start.value || end.value ? (start.value || '最早') + ' 至 ' + (end.value || '最新') : '全部日期',
].join(' · '))
const findings = computed(() => [...checked.value.values()].sort((a,b) => a.offset - b.offset))
const verifiedDays=computed(()=>verifiedTrend(findings.value))
const stats = computed(() => summarize(findings.value))
const minimum = ref(80)
const quick = computed(() => [
  {id:'coverage:zero',name:'有行情可用率为 0%'},
  ...metrics.map(k=>({id:'coverage:'+k,name:metricName[k]+'低于 '+minimum.value+'%'})),
  {id:'coverage:empty',name:'有指标无样本'},
].map(item=>({...item,count:findings.value.filter(f=>matchesCoverage(f,item.id,minimum.value)).length})))
const comparison = computed(()=>findings.value.slice(0,14).map(row=>({
  row, values:metrics.map(key=>({key,stat:metricCoverage(row,key)})),
})))
import {rankRepairs,repairTask} from '../recheck'
const queue=computed(()=>rankRepairs(findings.value))
const filtered = computed(() => filter.value==='priority'?queue.value.map(t=>t.row):findings.value.filter(f => {
  if (filter.value.startsWith('coverage:')) return matchesCoverage(f,filter.value,minimum.value)
  return filter.value==='all_issues' ? f.issues.length>0 : f.issues.includes(filter.value)
}))
const currentPage = computed(() => filter.value ? issuePage.value : page.value)
const total = computed(() => filter.value ? filtered.value.length : index.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))
const entries = computed(() => {
  const offset = currentPage.value * size.value
  if (filter.value) return filtered.value.slice(offset, offset+size.value).map(row => ({key:row, offset:row.offset, result:row}))
  return (index.value?.items ?? []).map((key,i) => ({key, offset:offset+i, result:checked.value.get(offset+i)}))
})
const hasMore = computed(() => task.value && task.value.next < task.value.until)
const canScan = computed(() => Boolean(index.value?.total && index.value.snapshot && !busy.value))
let sequence = 0
let inactive = false

function message(code: string) {
  if (code === 'report_unreadable') return '归档无法解析'
  const [section, reason] = code.split('.')
  if (section==='template') return ({
    evidence:'逐行证据缺失',exclusions:'存在统计排除项',verified:'模块核实率未达标',completeness:'模块完整度未达标'
  } as Record<string,string>)[reason]??'模板需核对'
  const title = section === 'closes' ? '收盘价' : fieldLabel(section)
  if (reason==='target_missed') return title+' · 未达时段最低目标'
  return title + ' · ' + (reason === 'empty_module' ? '模块无内容' : reasonLabels[reason] ?? reason ?? code)
}
function query(offset:number, limit:number, pinned=false) {
  const q = new URLSearchParams({report_type:kind.value, limit:String(limit), offset:String(offset)})
  if (start.value) q.set('start_date', start.value)
  if (end.value) q.set('end_date', end.value)
  if (pinned && index.value) {
    q.set('snapshot',index.value.snapshot)
    if (props.target) q.set('template_check','true')
  }
  return q
}
function stop() { sequence++; busy.value = '' }
function clearResults() {
  checked.value = new Map()
  task.value = undefined
  filter.value = ''
  detail.value = undefined
}
async function load(target = 0, reset = false) {
  stop()
  const id = sequence
  if (reset) { index.value = undefined; clearResults(); page.value = 0 }
  if (start.value && end.value && start.value > end.value) {
    error.value = '开始日期不能晚于结束日期。'
    return
  }
  busy.value = 'index'
  error.value = ''
  try {
    const offset = target * size.value
    let data:Inventory
    try {
      data = await api<Inventory>('/report-recheck/index?' + query(offset, size.value))
    } catch (e) {
      if (id !== sequence) return
      if (!(e instanceof ApiError) || e.status !== 404) throw e
      // A cached new client may meet an older server. Keep the original history readable.
      const rows = await api<ReportIndex[]>('/reports?' + query(offset, size.value + 1))
      data = { items: rows.slice(0,size.value).map(r => ({...r, version:r.latest_version})),
        snapshot:'', total:offset+rows.length }
    }
    if (id !== sequence) return
    if (index.value && index.value.snapshot !== data.snapshot) {
      clearResults()
      error.value = '归档、日历或行情已更新，旧结果已清除，请重新复检。'
    }
    if (target && !data.items.length) return load(0)
    if (target !== page.value) detail.value = undefined
    index.value = data
    page.value = target
    busy.value = ''
    if (pendingTarget && !inactive) {
      const pinned=pendingTarget
      pendingTarget=undefined
      const current=data.items[0]
      if (!current || current.trade_date!==pinned.trade_date || current.report_type!==pinned.report_type ||
          current.version!==pinned.version || !canScan.value) {
        error.value='所选版本已变化或无法核验，请重新查询最新版本。'
        return
      }
      await run(false)
      if(inactive||index.value!==data||error.value||busy.value)return
      if(checked.value.get(0)?.quality){
        await inspect(current,0)
        await nextTick()
        if(!inactive&&index.value===data)document.getElementById('review-details')?.scrollIntoView({block:'start'})
      }
    } else if (props.governance && canScan.value && !task.value && !error.value) void run(false)
  } catch {
    if (id === sequence) error.value = '读取目录失败，请重试。已显示的内容为上一次查询结果。'
  } finally {
    if (id === sequence) busy.value = ''
  }
}

function failure(e:unknown, text:string) {
  if (e instanceof ApiError && e.status === 409) {
    clearResults()
    index.value = undefined
    error.value = '复检期间正式归档、交易日历或行情发生变化。请点击「筛选」刷新目录后重新复检。'
  } else error.value = text
}
async function run(all:boolean, resume=false) {
  if (!canScan.value || !index.value) return
  const id = ++sequence
  const count = index.value.total
  if (!resume) {
    if (all) clearResults()
    const from = all ? 0 : page.value * size.value
    const until = all ? count : from + index.value.items.length
    task.value = {from, until, next:from, total:count, all}
  }
  const active = task.value
  if (!active) return
  detail.value = undefined
  error.value = ''
  busy.value = 'scan'
  try {
    await scan(active, (offset,limit) => api('/report-recheck?' + query(offset,limit,true) + '&summary=true'),
      () => sequence === id, (chunk,next) => {
        for (const row of chunk) checked.value.set(row.offset,row)
        triggerRef(checked)
        active.next = next
      })
  } catch(e) {
    if (sequence === id) failure(e,'复检中断，已保留完成的批次。检查网络或服务后可继续复检。')
  } finally {
    if (sequence === id) busy.value = ''
  }
}
async function inspect(row:ReportKey, offset:number) {
  if (detail.value?.offset === offset) { detail.value = undefined; return }
  const id = ++sequence
  detail.value = undefined
  error.value = ''
  busy.value = 'detail'
  try {
    const data = await api<{items:(ReportKey & {quality:ReportQuality|null})[]}>('/report-recheck?' + query(offset,1,true))
    if (id !== sequence) return
    const full = data.items[0]
    if (!full?.quality || full.trade_date !== row.trade_date || full.report_type !== row.report_type
        || full.version !== row.version) throw new Error('invalid_detail')
    detail.value = {offset, quality:full.quality}
  } catch(e) {
    if (sequence === id) failure(e,'未能读取本版详情，请刷新目录重试。')
  } finally {
    if (sequence === id) busy.value = ''
  }
}
const saved = ref('')
function revised(r:Receipt) {
  saved.value=r.trade_date+' · '+sessionTitle(r.report_type)+' 已新增 V'+r.version+'。已清除旧复检结果。'
  emit('changed')
  void load(page.value,true)
}
function nextPage(target:number) {
  if (filter.value) { issuePage.value = target; detail.value = undefined }
  else void load(target)
}
function resetDates() {
  if (start.value || end.value) { start.value = ''; end.value = '' }
  else void load(0)
}
watch([start,end,kind], () => { void load(0,true) })
watch(size, () => { filter.value = ''; detail.value = undefined; void load(0) })
watch([filter,minimum], () => { issuePage.value = 0; detail.value = undefined })
watch(() => props.governance, show => { if (show && !inactive && !task.value && canScan.value) void run(false) })
onMounted(() => { void load(0) })
onDeactivated(() => { inactive = true; stop() })
onBeforeUnmount(stop)
onActivated(() => {
  if (!inactive) return
  inactive = false
  today.value = beijingToday()
  void load(page.value)
})
</script>

<template>
  <section class="recheck" aria-label="历史报告质量复检" :aria-busy="!!busy">
    <BatchRepair v-if="governance" :template-check="!!target" :scope="findings" :disabled="!!busy" @saved="revised"/>
    <div class="card">
      <form class="history-tools" @submit.prevent="load(0)">
        <label>报告时段 <select class="archive-date" v-model="kind" :disabled="busy==='scan'">
          <option value="all">全部时段</option>
          <option v-for="s in sessions" :key="s.id" :value="s.id">{{s.title}}</option>
        </select></label>
        <label>开始日期 <input class="archive-date" type="date" v-model.lazy="start" :max="today" :disabled="busy==='scan'"></label>
        <label>结束日期 <input class="archive-date" type="date" v-model.lazy="end" :max="today" :disabled="busy==='scan'"></label>
        <n-button size="small" attr-type="submit" :disabled="busy==='scan'" :loading="busy==='index'">筛选</n-button>
        <n-button size="small" @click="resetDates" :disabled="busy==='scan'">全部日期</n-button>
      </form>
      <div class="line">
        <strong>历史报告质量复检</strong>
        <span class="muted small">{{ scope }}</span>
        <template v-if="busy==='scan'"><n-button size="small" @click="stop">暂停复检</n-button></template>
        <template v-else>
          <n-button v-if="hasMore" size="small" type="primary" :disabled="!canScan" @click="run(false,true)">继续复检</n-button>
          <n-button v-if="!filter" size="small" :disabled="!canScan" @click="run(false)">{{ checked.size ? '复检本页' : '开始复检' }}</n-button>
          <n-button size="small" type="primary" :disabled="!canScan" @click="run(true)">批量复检全部{{index?.snapshot ? ' '+index.total+' 份' : ''}}</n-button>
          <n-button size="small" v-if="checked.size || task" :disabled="!!busy" @click="clearResults">收起结果</n-button>
        </template>
      </div>
      <p class="muted small">仅检查筛选范围内的正式报告最新版本。每批最多 10 份，不改写原文、创建版本或发送通知。切换到其他功能时自动暂停。</p>
      <p v-if="target" class="muted small">从入库清单进入，本页复检沿用 Dot 严格模板。重新从导航打开历史复检可恢复常规检查。</p>
      <n-alert v-if="index && !index.snapshot" type="warning">当前服务未提供新版复检目录，已回退到历史列表。请在系统健康中核对部署版本。</n-alert>
      <n-alert v-if="saved" type="success" closable @close="saved=''">{{saved}}</n-alert>
      <n-alert v-if="error" type="error">{{ error }}</n-alert>
      <div v-if="task" class="line small" role="status">
        <progress :value="task.next-task.from" :max="task.until-task.from" aria-label="复检进度"></progress>
        <span>{{task.all?'全部复检':'单页复检'}}{{hasMore ? (busy==='scan'?'进行中':'已暂停') : '完成'}} · {{task.next-task.from}} / {{task.until-task.from}} 份</span>
        <span>{{ checked.size===index?.total ? '已覆盖全部筛选结果' : '当前只汇总已复检报告' }}</span>
      </div>
    </div>

    <template v-if="checked.size">
      <div class="metrics">
        <div><span>已复检 / 筛选总数</span><strong>{{ checked.size }} / {{ index?.total }}</strong></div>
        <div><span>需核对或补全</span><strong>{{ stats.affected }} 份</strong></div>
        <div><span>无法解析</span><strong>{{ stats.unreadable }} 份</strong></div>
      </div>
      <p class="muted small">{{target?'严格模板按有效内容核算完整度和核实率，已声明核实但无有效内容的模块不计入核实分子。':'模块完整度只反映是否填写。模块核实率按已核实来源声明统计。'}}图表和周月报还需逐条核对日期、口径和来源，请查看各项行情可用率。</p>
      <div class="card">
        <template v-if="governance">
        <header class="line"><h3>模块完整度趋势</h3><span class="muted small">最近 {{ Math.min(14, stats.days.length) }} 个已复检日期 · 从早到晚</span></header>
        <div class="trend">
          <div v-for="[day,c] in stats.days.slice(-14)" :key="day" :title="day+' · '+c.usable+' / '+c.total+' 个适用模块有内容'">
            <strong>{{ percentage(c) }}</strong>
            <div class="track"><div :style="{height:c.total?(100*c.usable/c.total)+'%':'0'}"></div></div>
            <time :datetime="day">{{day.slice(5)}}</time>
          </div>
        </div>
        </template>
        <details>
          <summary>模块核实率趋势 · 最近 {{verifiedDays.length}} 个可解析日期</summary>
          <p class="small muted">按日期合计各报告已核实模块和适用模块。无法解析的报告不计入。</p>
          <div v-for="[day,c] in verifiedDays" :key="day" class="line">
            <time>{{day}}</time><progress v-if="c.total" :max="c.total" :value="c.usable"/>
            <span>{{c.total?percentage(c):'不适用'}} （{{c.usable}} / {{c.total}}）</span>
          </div>
        </details>
        <h3>复检结果 · 内容与统计可用性</h3>
        <div class="coverage">
          <div v-for="[name,count] in [['模块完整度',stats.complete],['模块核实率',stats.verified]] as const" :key="name">
            <span class="muted small">{{name}}</span><strong :class="{missing: count.total && !count.usable}">{{percentage(count)}}</strong><span>{{count.usable}} / {{count.total}}</span>
          </div>
          <div v-for="k in metrics" :key="k">
            <span class="muted small">{{metricName[k]}}可用率</span>
            <strong :class="{missing:stats.data[k].total && !stats.data[k].usable}">
              {{stats.data[k].total ? percentage(stats.data[k]) : stats.samples[k].applicable ? '无样本' : stats.unreadable===findings.length ? '无法核验' : '不适用'}}
            </strong>
            <span v-if="stats.data[k].total">{{stats.data[k].usable}} / {{stats.data[k].total}}</span>
            <span class="muted small">适用 {{stats.samples[k].applicable}} 份 · 无样本 {{stats.samples[k].empty}} 份</span>
          </div>
        </div>
        <p class="muted small">仅汇总已复检的报告，收盘价只统计盘后证券。无法解析的报告不进入分母，— 表示没有适用数据。缺报请到自动发布中心查看。</p>
        <details class="compare">
          <summary>逐份对比行情可用率 · 最近 {{comparison.length}} 份已复检报告</summary>
          <div class="table-scroll"><table>
            <thead><tr><th>交易日 · 时段 · 版本</th><th v-for="k in metrics" :key="k">{{metricName[k]}}</th></tr></thead>
            <tbody><tr v-for="{row,values} in comparison" :key="row.offset">
              <td>
                <button v-if="row.quality" class="reason" @click="emit('open',row.trade_date,row.version,row.report_type)">{{row.trade_date}} · {{sessionTitle(row.report_type)}} · V{{row.version}}</button>
                <span v-else>{{row.trade_date}} · {{sessionTitle(row.report_type)}} · V{{row.version}} · 无法解析</span>
              </td>
              <td v-for="{key,stat} in values" :key="key">
                <template v-if="stat?.total">
                  <progress :aria-label="metricName[key]+'可用率'" :max="stat.total" :value="stat.usable"></progress>
                  <span :class="{missing:!stat.usable}">{{percentage(stat)}} · {{stat.usable}} / {{stat.total}}</span>
                </template>
                <span v-else>{{metricText(row,key)}}</span>
              </td>
            </tr></tbody>
          </table></div>
        </details>
      </div>
      <div class="card">
        <div class="line">
          <button class="reason" :disabled="!!busy" :aria-pressed="filter==='priority'" @click="filter=filter==='priority'?'':'priority'">历史修复工作台 · {{queue.length}} 份</button>
          <span v-if="filter==='priority'">已复检范围 · P0 优先查证，P1 修订，P2 检查缺样。同级按日期倒序。点击质量明细逐份预检。</span>
          <strong>行情快筛</strong>
          <label>可用率低于 <select v-model.number="minimum" class="archive-date" :disabled="!!busy">
            <option v-for="n in [100,90,80,70,60,50,25,10,1]" :key="n" :value="n">{{n}}%</option>
          </select></label>
        </div>
        <p class="muted small">只筛选已复检报告，不改变投递要求。有样本但全部不可用才计为 0%。无样本单独列出，不适用的指标和无法解析的报告不计入。按原始条数判断，接近整数门槛且未达到时用「小于」标识。</p>
        <div class="line shortcuts">
          <button v-for="q in quick" :key="q.id" class="reason" :disabled="!!busy" :aria-pressed="filter===q.id" @click="filter=filter===q.id?'':q.id">{{q.name}} · {{q.count}} 份</button>
        </div>
        <div class="line">
          <strong>问题汇总</strong>
          <select class="archive-date" v-model="filter" aria-label="按问题定位报告" :disabled="!!busy">
            <option value="">全部报告</option>
            <optgroup label="行情快筛">
              <option v-for="q in quick" :key="q.id" :value="q.id">{{q.name}} · {{q.count}} 份</option>
            </optgroup>
            <option value="priority">按修复优先级 · {{queue.length}} 份</option>
            <option value="all_issues">需核对或补全 · {{stats.affected}} 份</option>
            <option v-for="[code,n] in stats.issues" :value="code" :key="code">{{message(code)}} · {{n}} 份</option>
          </select>
          <n-button v-if="filter" size="small" :disabled="!!busy" @click="filter=''">返回全部报告</n-button>
        </div>
        <p v-if="!stats.affected" class="muted small">已复检报告没有字段提示或空缺模块，仍可展开核实状态。</p>
        <template v-else>
          <p class="muted small">点击问题定位到日期、时段和版本。同一份报告可能有多个问题，模块为空不一定是错误。</p>
          <div class="line">
            <button v-for="[code,n] in stats.issues.slice(0,5)" :key="code" class="reason" :disabled="!!busy" :aria-pressed="filter===code" @click="filter=filter===code?'':code">{{message(code)}} · {{n}} 份</button>
          </div>
          <p v-if="filter" class="muted small">查看对应报告及来源，核实后通过正常修订流程提交，再重新复检。无法解析的版本请先核对备份。</p>
        </template>
      </div>
    </template>

    <div class="card">
      <div class="line">
        <h3>{{ filter ? '问题清单' : '历史日报' }}</h3>
        <span v-if="index?.snapshot" class="muted small">{{total}} 份</span>
        <label>每页 <select v-model.number="size" class="archive-date" :disabled="!!busy">
          <option v-for="n in [10,20,50]" :key="n" :value="n">{{n}}</option>
        </select> 份</label>
      </div>
      <div v-if="entries.length" class="table-scroll">
        <table>
          <thead><tr><th>交易日</th><th>报告时段</th><th>最新版本</th><th>模块完整度</th><th>模块核实率</th><th>行情可用 / 总数 · 可用率</th><th>问题</th><th>操作</th></tr></thead>
          <tbody>
            <template v-for="{key,offset,result} in entries" :key="key.trade_date+key.report_type+key.version">
              <tr>
                <td>{{key.trade_date}}</td><td>{{sessionTitle(key.report_type)}}</td><td>V{{key.version}}</td>
                <td>{{result?.quality ? percentage(moduleCoverage(result.quality)) : '—'}}</td>
                <td>{{result?.quality ? percentage(verificationCoverage(result.quality)) : '—'}}</td>
                <td><template v-if="result?.quality">
                  <span class="fraction" :class="{missing: metricCoverage(result,k)?.total && !result.quality.statistics[k].usable}" v-for="k in metrics" :key="k">
                    {{metricName[k]}} {{metricText(result,k)}}
                  </span>
                </template><template v-else>{{result?'无法解析':'未复检'}}</template></td>
                <td>{{result?result.issues.length+' 项':'—'}}<div v-if="filter==='priority'&&result">P{{repairTask(result)?.rank}} · {{repairTask(result)?.hint}}</div></td>
                <td><div class="line">
                  <n-button v-if="!result || result.quality" size="tiny" @click="emit('open', key.trade_date, key.version, key.report_type)">查看日报</n-button>
                  <n-button v-if="result?.quality" size="tiny" :disabled="!!busy" @click="inspect(key,offset)">{{detail?.offset===offset?'收起':'质量明细'}}</n-button>
                  <span v-if="result && !result.quality">请核对备份</span>
                </div></td>
              </tr>
              <tr v-if="detail?.offset===offset"><td colspan="8" class="detail" id="review-details">
                <p v-if="result?.quality?.empty_modules.length">空缺模块 · {{result.quality.empty_modules.map(k=>fieldLabel(k)).join('、')}}</p>
                <p v-if="detail.quality.acceptance" role="status">严格验收 · {{detail.quality.acceptance.met?'达到模板要求':qualityNote(detail.quality.acceptance)}}</p>
                <QualityDetails :quality="detail.quality" :identity="key"/>
                <details class="revision">
                  <summary>修订或补全此报告 · 先预览变更</summary>
                  <ReportImport :revision="key" :template-check="!!target" @saved="revised"/>
                </details>
              </td></tr>
            </template>
          </tbody>
        </table>
      </div>
      <p v-else-if="busy==='index'" role="status" class="empty">正在读取报告目录</p>
      <p v-else-if="!error" role="status" class="empty">没有符合条件的报告。</p>
      <div v-if="index" class="pager">
        <n-button size="small" :disabled="!currentPage||!!busy" @click="nextPage(currentPage-1)">上一页</n-button>
        <span>第 {{currentPage+1}} 页{{index.snapshot?' / 共 '+pages+' 页':''}}</span>
        <n-button size="small" :disabled="currentPage+1>=pages||!!busy" @click="nextPage(currentPage+1)">下一页</n-button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.revision{margin:12px 0;white-space:normal;overflow-wrap:anywhere}.revision summary{color:var(--accent);cursor:pointer}
.recheck{display:grid;gap:14px;min-width:0;grid-template-columns:minmax(0,1fr)}
.card{background:var(--panel);padding:16px;border:1px solid var(--border);border-radius:10px;min-width:0}
.line{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px}
h3{font-size:15px;margin:4px 0}
p{margin:9px 0;line-height:1.6}
progress{accent-color:var(--accent);max-width:100%}
.reason{border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text);text-align:left;padding:6px 10px;overflow-wrap:anywhere}
.reason[aria-pressed=true]{color:var(--accent);border-color:var(--accent)}
.trend{overflow-x:auto;display:flex;align-items:end;gap:6px;margin:14px 0 20px}
.trend>div{flex:1;min-width:56px;max-width:110px;display:grid;justify-items:center;gap:5px;font-size:12px}
.track{width:65%;height:105px;background:var(--bg);display:flex;align-items:end;border-radius:4px}
.track>div{background:var(--accent);border-radius:4px;width:100%}
.coverage{display:grid;grid-template-columns:repeat(auto-fit,minmax(102px,1fr));gap:10px;margin-top:10px}
.coverage>div{padding:10px;background:var(--bg);border-radius:8px;display:grid;gap:4px}
.coverage strong{font-size:20px;font-variant-numeric:tabular-nums}
.fraction{display:block;white-space:nowrap;line-height:1.8}
.missing{color:#a44826}
.dark .missing{color:#ffc087}
table{margin-top:12px}
.shortcuts{margin-bottom:16px}
.compare summary{cursor:pointer;color:var(--accent)}
.compare progress{display:block;height:8px;width:110px}
.compare td{white-space:nowrap;font-variant-numeric:tabular-nums}
td:first-child{white-space:nowrap}
td.detail{white-space:normal;max-width:none}
</style>
