import { financeUnitCompatible } from './financeFormat.ts'

// View metadata only. Never write normalized keys or rounded display values into the archive.
type Row = Record<string, unknown>
export type FieldGroup = { key: string; fields: string[]; conflict: boolean }
type Family = { keys: string[]; kind: 'name'|'count'|'percent'|'cash' }
const change: Family = { keys: ['pct_change', 'change_pct', 'price_change_ratio_pct'], kind: 'percent' }
const turnover: Family = { keys: ['turnover_cny', 'turnover', 'amount_cny'], kind: 'cash' }
const breadth: Family[] = [
  { keys: ['advance_count', 'up_count'], kind: 'count' },
  { keys: ['decline_count', 'down_count'], kind: 'count' },
]
const aliases: Record<string, Family[]> = {
  sector_rankings: [{ keys: ['name','sector_name'], kind: 'name' }, change, turnover],
  market_indices: [{ keys: ['name','index_name'], kind: 'name' }, change, turnover],
  stock_daily: [change, turnover],
  market_funds: [{ keys: ['turnover_cny', 'amount_cny'], kind: 'cash' }],
  market_summary: breadth,
  market_sentiment: breadth,
}

// Do not coerce adjacent large decimal strings to the same floating point value.
function comparable(row: Row, key: string, kind: Family['kind']) {
  const value = row[key]
  if (kind === 'name') return typeof value === 'string' ? value.trim() : undefined
  if (typeof value !== 'number' && typeof value !== 'string') return
  if ((kind==='cash' || kind==='percent') && !financeUnitCompatible(row,key)) return
  if (kind === 'count' && !/^\d+$/.test(String(value))) return
  const parts = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(String(value))
  if (!parts) return
  const whole = parts[2].replace(/^0+(?=\d)/,'')
  const fraction = (parts[3] || '').replace(/0+$/,'')
  return (parts[1] === '-' && (whole!=='0' || fraction) ? '-' : '') + whole + '.' + fraction
}

export function groupFields(row: Row, section = '') {
  const families = Object.hasOwn(aliases, section) ? aliases[section] : []
  const result = new Map<string, FieldGroup>()
  for (const field of Object.keys(row)) {
    const family = families.find(f => f.keys.includes(field))
    const key = family?.keys[0] ?? field
    if (result.has(key)) continue
    const fields = family ? family.keys.filter(k => Object.hasOwn(row,k)) : [field]
    const values = fields.filter(k => row[k] != null && row[k] !== '')
    const normalized = family && values.length>1 ? values.map(k=>comparable(row,k,family.kind)) : []
    const conflict = normalized.some(v=>v===undefined || v!==normalized[0])
    // Prefer the first populated alias, but keep every original key available for inspection.
    if (values.length && values[0]!==fields[0]) fields.unshift(...fields.splice(fields.indexOf(values[0]),1))
    result.set(key, {key,fields,conflict})
  }
  return result
}

const primary = ['rank','code','name','market','thscode','close','last_price','pct_change','turnover_cny','volume','trade_date']
export function layoutFields(rows: Map<string,FieldGroup>[], section = '') {
  const headers = new Map<string,Set<string>>(), conflicts = new Set<string>()
  let combined = 0, disputed = 0
  for (const row of rows) for (const {key,fields,conflict} of row.values()) {
    if (!headers.has(key)) headers.set(key,new Set())
    for (const field of fields) headers.get(key)!.add(field)
    if (conflict) { conflicts.add(key); disputed++ }
    else if (fields.length>1) combined++
  }
  const keys = [...headers.keys()]
  const compact = ['sector_rankings','market_indices','stock_daily'].includes(section) && keys.length>10
  const first = compact ? primary : ['code','name','market']
  const visible = [...first.filter(k=>headers.has(k)), ...keys.filter(k=>!first.includes(k) && (!compact || conflicts.has(k)))]
  const shown = new Set(visible)
  const extra = keys.filter(k=>!shown.has(k))
  return { visible, extra, combined, disputed, headers }
}
