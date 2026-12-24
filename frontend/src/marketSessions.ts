export const sessions = [
  { id:'pre_market', title:'盘前简报', time:'09:00', cutoff:'当日 09:15' },
  { id:'intraday', title:'开盘分析', time:'10:00', cutoff:'当日 10:15' },
  { id:'post_market', title:'盘后复盘', time:'20:30', cutoff:'下一交易日 09:15' },
] as const

export type MarketSession = typeof sessions[number]['id']
export function sessionInfo(value?:string|null) {
  return sessions.find(s=>s.id===value) ?? sessions[2]
}
export function sessionTitle(value:string) {
  return value==='unknown' ? '未知时段' : sessionInfo(value).title
}
