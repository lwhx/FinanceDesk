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
export function metricCoverage(row:Review, key:Metric) {
  if (!row.quality || (key==='closes' && row.report_type!=='post_market')) return
  if (key!=='closes' && row.quality.modules[key]==='not_applicable') return
  return row.quality.statistics[key]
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
  return value.total ? Math.round(1000 * value.usable / value.total) / 10 + '%' : '—'
}

export function moduleCoverage(quality: Review['quality']) {
  if (!quality) return counts()
  const { total } = verificationCoverage(quality)
  return { usable: total - quality.empty_modules.length, total }
}

export function verificationCoverage(quality: ReportQuality) {
  const total = Object.keys(quality.modules).length - (quality.counts.not_applicable ?? 0)
  return { usable: quality.counts.verified ?? 0, total }
}

export function finding(row: Review, offset: number): Finding {
  const q = row.quality
  const issues = q ? [...new Set([
    ...q.warnings,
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
      if (key === 'closes' && row.report_type !== 'post_market') continue
      data[key].total += q.statistics[key].total
      data[key].usable += q.statistics[key].usable
    }
  }
  return { complete, verified, data, affected, unreadable,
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
