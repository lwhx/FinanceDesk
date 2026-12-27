import type { ReportQuality } from './api'
import type { MarketSession } from './marketSessions'

export type ReportKey = { trade_date: string; report_type: MarketSession; version: number }
export type Inventory = { items: ReportKey[]; total: number; snapshot: string }
export type Review = ReportKey & { quality: (ReportQuality & { empty_modules: string[] }) | null }
export type Finding = Review & { offset: number; issues: string[] }
type Slice = { items: Review[]; more: boolean }
type Counts = { usable: number; total: number }
const counts = (): Counts => ({ usable: 0, total: 0 })
export const metrics = ['market_indices', 'sector_rankings', 'closes'] as const

export type Metric = typeof metrics[number]
export function applicableMetric(quality:ReportQuality, key:Metric, session=quality.session) {
  if (key!=='closes') return quality.modules[key]!=='not_applicable'
  return session==='post_market' && ['stock_daily','portfolio_snapshot'].some(k=>quality.modules[k]!=='not_applicable')
}
export function metricCoverage(row:Review, key:Metric) {
  if (!row.quality || !applicableMetric(row.quality,key,row.report_type)) return
  return row.quality.statistics[key]
}

export function metricText(row: Review, key:Metric) {
  const count=metricCoverage(row,key)
  if (!count) return row.quality?'不适用':'无法解析'
  return count.total ? count.usable+' / '+count.total+' · '+percentage(count) : '无样本'
}

// Compare the raw fraction. A missing sample is different from rejected rows.
export function matchesCoverage(row:Review, filter:string, minimum:number) {
  return metrics.some(key=>{
    const stat=metricCoverage(row,key)
    if (!stat) return false
    if (!stat.total) return filter==='coverage:empty'
    if (filter==='coverage:zero') return !stat.usable
    return filter==='coverage:'+key && stat.usable*100 < minimum*stat.total
  })
}

export function percentage(value: Counts) {
  if (!value.total) return '—'
  const exact = 100 * value.usable / value.total
  const rounded = Math.round(exact * 10) / 10
  // All cutoffs are integer percentages. Do not round a failing ratio up
  // to an exact threshold, or a tiny positive fraction down to zero.
  if (rounded === 0 && value.usable > 0) return '<0.1%'
  if (Number.isInteger(rounded) && value.usable*100 < rounded*value.total) return '<'+rounded+'%'
  return rounded+'%'
}

export function moduleCoverage(quality: Review['quality']) {
  if (!quality) return counts()
  if(quality.targets) {
    const {usable,total}=quality.targets.completeness
    return {usable,total}
  }
  const { total } = verificationCoverage(quality)
  return { usable: total - quality.empty_modules.length, total }
}

export function verificationCoverage(quality: ReportQuality) {
  if(quality.targets) {
    const {usable,total}=quality.targets.verified
    return {usable,total}
  }
  const total = Object.keys(quality.modules).length - (quality.counts.not_applicable ?? 0)
  return { usable: quality.counts.verified ?? 0, total }
}

export function finding(row: Review, offset: number): Finding {
  const q = row.quality
  const issues = q ? [...new Set([
    ...q.warnings,
    ...(q.acceptance?.failed??[]).map(k=>k+'.target_missed'),
    ...(q.targets && !q.targets.completeness.met ? ['template.completeness'] : []),
    ...(q.targets && !q.targets.verified.met ? ['template.verified'] : []),
    ...(q.acceptance?.exclusions ? ['template.exclusions'] : []),
    ...(q.acceptance?.evidence_missing ? ['template.evidence'] : []),
    ...q.empty_modules.map(section => section + '.empty_module'),
  ])] : ['report_unreadable']
  return { ...row, offset, issues }
}

// Count each report once per issue. Coverage is weighted by the available
// denominators, not an average of percentages from different-sized reports.
export function summarize(rows: Finding[]) {
  const days = new Map<string, Counts>()
  const issues = new Map<string, number>()
  const complete = counts(), verified = counts()
  const data = { market_indices: counts(), sector_rankings: counts(), closes: counts() }
  const sample=()=>({applicable:0,empty:0})
  const samples={market_indices:sample(),sector_rankings:sample(),closes:sample()}
  let affected = 0, unreadable = 0
  for (const row of rows) {
    if (row.issues.length) affected++
    for (const issue of row.issues) issues.set(issue, (issues.get(issue) ?? 0) + 1)
    const daily = days.get(row.trade_date) ?? counts()
    days.set(row.trade_date, daily)
    const q = row.quality
    if (!q) { unreadable++; continue }
    const coverage = moduleCoverage(q)
    daily.usable += coverage.usable
    daily.total += coverage.total
    complete.usable += coverage.usable
    complete.total += coverage.total
    const checked = verificationCoverage(q)
    verified.usable += checked.usable
    verified.total += checked.total
    for (const key of metrics) {
      const stat=metricCoverage(row,key)
      if (!stat) continue
      samples[key].applicable++
      if (!stat.total) samples[key].empty++
      data[key].total += stat.total
      data[key].usable += stat.usable
    }
  }
  return { complete, verified, data, samples, affected, unreadable,
    days: [...days].sort(([a], [b]) => a.localeCompare(b)),
    issues: [...issues].sort((a,b) => b[1] - a[1] || a[0].localeCompare(b[0])) }
}

export type Scan = { from: number; until: number; next: number; total: number; all: boolean }

// Only a fully received, still-current chunk advances the resume point.
// A stale response after logout, filter changes or cancellation is ignored.
export async function scan(
  task: Scan,
  read: (offset: number, limit: number) => Promise<Slice>,
  current: () => boolean,
  commit: (rows: Finding[], next: number) => void,
) {
  for (let offset = task.next; offset < task.until && current();) {
    const limit = Math.min(10, task.until - offset)
    const { items, more } = await read(offset, limit)
    if (!current()) return
    if (items.length !== limit || more !== (offset + limit < task.total)
      || items.some(r => r.quality && !Array.isArray(r.quality.empty_modules))) {
      throw new Error('inconsistent_recheck_page')
    }
    commit(items.map((row, i) => finding(row, offset + i)), offset + limit)
    offset += limit
  }
}


export function verifiedTrend(rows:Finding[]){
  const byDate=new Map<string,Counts>()
  for(const row of rows) {
    if(!row.quality)continue
    const c=verificationCoverage(row.quality)
    const d=byDate.get(row.trade_date)??counts()
    d.usable+=c.usable
    d.total+=c.total
    byDate.set(row.trade_date,d)
  }
  return [...byDate].sort(([a],[b])=>a.localeCompare(b)).slice(-14)
}

export function repairRows(quality:ReportQuality) {
  type Reason={field:string;reason:string;missing:boolean;hint?:string}
  const grouped=new Map<string,{section:string;row:number;issues:Reason[]}>()
  for(const group of quality.exclusions??[]) {
    const missing=new Set(group.missing_indices)
    for(const i of new Set(group.indices)){
      const key=group.section+'/'+i
      const entry=grouped.get(key)??{section:group.section,row:i+1,issues:[] as Reason[]}
      entry.issues.push({field:group.field,reason:group.reason,missing:missing.has(i),hint:group.hint})
      grouped.set(key,entry)
    }
  }
  // Strict verification can fail solely because a valid legacy module lacks
  // explicit evidence. Keep these rows actionable without double-counting.
  for(const missing of quality.preflight?.explicit_evidence??[]) {
    for(const row of missing.row_numbers??[]) {
      const key=missing.section+'/'+(row-1)
      const entry=grouped.get(key)??{section:missing.section,row,issues:[] as Reason[]}
      if(!entry.issues.some(i=>i.field===missing.field)) {
        entry.issues.push({field:missing.field,reason:'missing_row_evidence',missing:true,
          hint:'对照原始来源补全本行。无法核实请保留原状。'})
      }
      grouped.set(key,entry)
    }
  }
  return [...grouped.values()].sort((a,b)=>a.section.localeCompare(b.section)||a.row-b.row)
}

export function repairTask(row:Finding) {
  if(!row.quality)return {rank:0,hint:'无法解析，先核对备份和原稿'}
  if(row.issues.some(s=>/conflict|invalid_source|source_missing/.test(s)))
    return {rank:0,hint:'先查来源或冲突，勿直接覆盖'}
  if(row.quality.acceptance?.evidence_missing)
    return {rank:0,hint:'逐行补齐交易日、核实状态和来源编号，保留无法证实的记录'}
  const names={market_indices:'指数',sector_rankings:'板块',closes:'收盘价'}
  if(row.quality.acceptance?.failed.length)
    return {rank:0,hint:row.quality.acceptance.failed.map(k=>names[k]).join('、')+' 未达到时段最低目标'}
  const zero=metrics.flatMap(k=>{
    const stat=metricCoverage(row,k)
    return stat?.total&&!stat.usable?[names[k]+' 0/'+stat.total]:[]
  })
  if(zero.length)return {rank:0,hint:zero.join('、')+' 不可用，请核对这些指标的来源和日期'}
  if(row.issues.length||metrics.some(k=>{
    const stat=metricCoverage(row,k)
    return stat&&stat.total>stat.usable
  }))return {rank:1,hint:'打开质量明细，核对警告和排除项'}
  if(matchesCoverage(row,'coverage:empty',1))return {rank:2,hint:'核对无样本指标是否需要补录'}
}
export function rankRepairs(rows:Finding[]){
  return rows.flatMap(row=>{
    const task=repairTask(row)
    return task?[{row,...task}]:[]
  }).sort((a,b)=>a.rank-b.rank||b.row.trade_date.localeCompare(a.row.trade_date)||a.row.offset-b.row.offset)
}
