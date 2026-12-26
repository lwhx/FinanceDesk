import { archiveStamp } from './time.ts'

export const quoteLabels: Record<string,string> = {
  open: '开盘', high: '最高', low: '最低', close: '收盘', volume: '成交量',
}

export type FieldSource = {
  provider?:string; tool?:string; acquired_at?:string; legacy?:boolean
  section?:string; version?:number; source_ids?:string[]
}
export function sourceLabel(source:FieldSource) {
  const kind = source.section === 'portfolio_snapshot' ? '持仓快照' : '个股行情'
  const origin = source.version ? [kind+' V'+source.version,...(source.source_ids ?? [])]
    : [source.legacy?'旧记录仅知最后来源':'']
  return [...origin,source.provider,source.tool,source.acquired_at && archiveStamp(source.acquired_at)]
    .filter(Boolean).join(' · ')
}

export function explicitSessions(input:string) {
  const seen = new Set<string>()
  const rows = input.trim().split(/\r?\n/)
  if(rows.length>732) throw new Error('每批最多 732 个日期。')
  return rows.map((row,index)=>{
    const match = /^(\d{4}-\d\d-\d\d)(?:\s*[,，]\s*|\s+)(开市|休市|1|0)$/.exec(row.trim())
    const day = match?.[1] ?? ''
    if(!match || day < '1990-01-01' || day > '2100-12-31' || !Number.isFinite(Date.parse(day))
      || new Date(day).toISOString().slice(0,10)!==day)
      throw new Error('第 '+(index+1)+' 行日期或状态无效。示例 2026-01-05 开市')
    if(seen.has(day)) throw new Error(day+' 重复，请核实后只保留一条。')
    seen.add(day)
    return {trade_date:day,is_open:['开市','1'].includes(match[2])}
  })
}

export function repairTask(market:string,code:string,start_date:string,end_date:string) {
  const query = {start_date,end_date,symbols:[{market,code}]}
  return [
    '请用 FinanceDesk 的 get_market_backfill_plan 查询 '+JSON.stringify(query)+'。',
    '先核对未知日历并用 sync_trading_calendar 预览明确的开休市日期，缺失日历补齐后重新查询。',
    '从可用的同花顺等已授权数据源取得同日未复权行情，核对上市、停牌及成交量单位。无法核实时保留缺口，冲突单独列出。',
    '按来源分组用 sync_price_history 预览。只预览，先向我列出受影响日期、来源与冲突，等待确认后再携带 confirmation 保存并复查。'
  ].join('\n')
}
