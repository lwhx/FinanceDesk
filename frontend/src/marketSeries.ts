import type { Report } from './api'

export type DailySection = 'market_indices' | 'sector_rankings'
type RecordRow = Record<string, unknown>

function identity(row: RecordRow, section: DailySection) {
  const key = row.series_id
  if(typeof key === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}$/.test(key)) return key
  if(section === 'sector_rankings' && !('series_id' in row)
    && typeof row.thscode === 'string' && /^[0-9]{6}\.TI$/i.test(row.thscode)) return 'ths:'+row.thscode.toUpperCase()
  if(section === 'market_indices' && typeof row.market === 'string' && ['SH','SZ','BJ'].includes(row.market)
    && typeof row.code === 'string' && /^[0-9]{6}$/.test(row.code)) return row.market+':'+row.code
  return undefined
}

// Keep named legacy rows displayable. Reject ambiguous IDs before filtering individual values.
export function dailySeries(report: Report | undefined, section: DailySection) {
  const rows = report?.[section]
  if(!report || !Array.isArray(rows) || report.data_quality[section]?.status !== 'verified') return []
  const keys = rows.map(row => row && typeof row === 'object' ? identity(row, section) : undefined)
  const counts = new Map<string, number>()
  for(const key of keys) if(key) counts.set(key,(counts.get(key) ?? 0)+1)
  return rows.flatMap((row,i)=>{
    const key = keys[i]
    if(!row || typeof row !== 'object' || (key && counts.get(key)!==1)) return []
    if('trade_date' in row && row.trade_date!==report.trade_date) return []
    const name = [row.name, row.thscode, row.code, key].find(v=>typeof v==='string' && v.trim())
    if(!name) return []
    const raw = row.pct_change
    if((typeof raw!=='number' && typeof raw!=='string') || !/^-?[0-9]{1,18}(\.[0-9]{1,8})?$/.test(String(raw))) return []
    const change = Number(raw)
    if(!Number.isFinite(change) || change < -100 || change > 10000) return []
    return [{name:String(name).trim(), id:key || '#'+i, change, pct_change:change,
      label:(change>0?'+':'')+change.toFixed(2)+'%'}]
  })
}

export type DailySeries = ReturnType<typeof dailySeries>
