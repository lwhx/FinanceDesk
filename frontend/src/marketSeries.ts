import type { Report, ReportQuality } from './api'
import { decimalText, formatFinance } from './financeFormat.ts'

export type DailySection = 'market_indices' | 'sector_rankings'
type RecordRow = Record<string, unknown>

function identity(row: RecordRow, section: DailySection) {
  const key = row.series_id
  if (typeof key === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}$/.test(key)) return key
  if (section === 'sector_rankings' && !('series_id' in row)
      && typeof row.thscode === 'string' && /^[0-9]{6}\.TI$/i.test(row.thscode)) return 'ths:' + row.thscode.toUpperCase()
  if (section === 'market_indices' && typeof row.market === 'string' && ['SH','SZ','BJ'].includes(row.market)
      && typeof row.code === 'string' && /^[0-9]{6}$/.test(row.code)) return row.market + ':' + row.code
  return undefined
}

// Values are percentage points. Never guess units or pick a winner among conflicting aliases.
function percentage(row: RecordRow) {
  for (const field of ['unit', 'pct_change_unit', 'change_pct_unit', 'price_change_ratio_pct_unit']) {
    if (field in row && row[field] !== '%' && row[field] !== 'percent') return
  }
  let change: number | undefined
  for (const field of ['pct_change', 'change_pct', 'price_change_ratio_pct']) {
    if (!(field in row)) continue
    const raw = row[field]
    if ((typeof raw !== 'number' && typeof raw !== 'string') || !/^-?[0-9]{1,18}(\.[0-9]{1,8})?$/.test(decimalText(raw))) return
    const value = Number(raw)
    if (!Number.isFinite(value) || value < -100 || value > 10000 || (change !== undefined && change !== value)) return
    change = value
  }
  return change
}

export function dailySeries(report: Report | undefined, section: DailySection, quality?: ReportQuality) {
  const rows = report?.[section]
  const status = report?.data_quality[section]?.status
  const eligible = quality?.rows?.[section]?.usable_indices
  const accepted = Array.isArray(eligible) ? new Set(eligible) : undefined
  const displayOnly = new Set(quality?.rows?.[section]?.display_only_indices)
  if (!report || !Array.isArray(rows) || (status !== 'verified' && !(status === 'partial' && accepted))) return []
  const keys = rows.map(row => row && typeof row === 'object' ? identity(row, section) : undefined)
  const counts = new Map<string, number>()
  for (const key of keys) if (key) counts.set(key, (counts.get(key) ?? 0) + 1)
  return rows.flatMap((row,i) => {
    const key = keys[i]
    if (!row || typeof row !== 'object' || (key && counts.get(key) !== 1)) return []
    if ('trade_date' in row && row.trade_date !== report.trade_date) return []
    // The server checks source IDs, dates and verification on the exact archived version.
    // A legacy named row without an ID stays visible but never enters aggregate statistics.
    if ('verification_status' in row && row.verification_status !== 'verified') return []
    if (status === 'partial' && (row.verification_status !== 'verified' || row.trade_date !== report.trade_date)) return []
    if (accepted) {
      if (!(key ? accepted : displayOnly).has(i)) return []
    } else if (status !== 'verified' || ('source_ids' in row && (key || !displayOnly.has(i)))) return []
    const alias = section === 'market_indices' ? row.index_name : row.sector_name
    const name = [row.name, alias, row.thscode, row.code, key].find(v => typeof v === 'string' && v.trim())
    const change = percentage(row)
    if (!name || change === undefined) return []
    return [{ name:String(name).trim(), id:key || '#' + i, displayOnly: !key, change, pct_change:change,
      label:formatFinance('pct_change', change)!.text }]
  })
}

export type DailySeries = ReturnType<typeof dailySeries>
