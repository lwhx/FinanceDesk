import {sessions} from './marketSessions.ts'
import type {ReportKey} from './recheck'
type Source={symbols?:string[];security_type?:string;price_basis?:string;id:string;provider:string;tool:string;acquired_at:string;data_date:string;status:string}
type Row=Record<string,unknown>
const patterns:Record<string,RegExp>={
  market_indices:/index|indices|指数/i, sector_rankings:/sector|industry|board|index|concept|板块|行业/i,
  stock_daily:/prices?|stock|fund|quote|行情|收盘/i, portfolio_snapshot:/portfolio|holdings|positions|持仓/i,
  dragon_tiger_list:/dragon|tiger|龙虎榜/i,
}
export function sourceFits(section:string,row:Row,s:Source){
  const symbol=String(row.market??'')+String(row.code??'')
  if(s.symbols&&!s.symbols.includes(symbol))return false
  if(['market_indices','sector_rankings'].includes(section))
    return (!s.security_type||s.security_type==='index')&&!/fund_|基金|_nav|a_share_prices/i.test(s.tool)
  if(!['stock_daily','portfolio_snapshot'].includes(section))return true
  const fund=/^(SH5|SZ1[568])/.test(symbol),stock=/^(SH[69]|SZ[023]|BJ[489])/.test(symbol)
  if(s.security_type==='index'||stock&&s.security_type==='fund'||fund&&s.security_type==='stock')return false
  if((stock||fund)&&/(^|_)nav(_|$)|净值|calendar|日历|_index_|指数/i.test(s.tool))return false
  if(stock&&/fund|基金|etf/i.test(s.tool)||fund&&/a_share_prices|个股行情/i.test(s.tool))return false
  return !s.price_basis||s.price_basis===row.price_basis
}
// Narrow the source list. Matches are suggestions only, never a claim of verification.
export function candidates(section:string,row:Row,sources:Source[],day:string,generated:string,closing:boolean){
  if(row.trade_date&&row.trade_date!==day)return []
  const start=Date.parse(day+(closing&&row.close!=null&&['stock_daily','portfolio_snapshot'].includes(section)?
    'T15:00:00+08:00':'T00:00:00+08:00'))
  const refs=row.source_ids
  if(refs!=null&&!Array.isArray(refs))return []
  const valid=sources.filter(s=>{
    const at=Date.parse(s.acquired_at)
    return sourceFits(section,row,s)&&s.status==='verified'&&s.data_date===day&&at>=start&&at<=Date.parse(generated)
  })
  if(Array.isArray(refs)&&refs.length)return valid.filter(s=>refs.includes(s.id)).map(s=>({...s,reason:'原行已引用'}))
  return valid.map(s=>({...s,reason:['stock_daily','portfolio_snapshot'].includes(section)&&row.code&&!s.symbols?'代码范围未声明，请人工核实':patterns[section]?.test(s.tool)?'工具类型相符':'仅日期和模块相符'}))
    .sort((a,b)=>Number(b.reason.startsWith('工具'))-Number(a.reason.startsWith('工具')))
}
export function draftKey(raw:string,scope:ReportKey[]):ReportKey{
  const report=JSON.parse(raw)
  const session=report?.report_type==='daily_market'||report?.report_type===undefined?'post_market':report.report_type
  if(!sessions.some(s=>s.id===session)||report?.is_test||report?.market_summary?.is_test)throw Error()
  const key=scope.find(s=>s.trade_date===report?.trade_date&&s.report_type===session&&s.version===report?.base_version)
  if(!key)throw Error()
  return {trade_date:key.trade_date,report_type:key.report_type,version:key.version}
}

export function candidateGroups(rows:Row[],suggest:(r:Row)=>{id:string;reason:string}[]){
  const groups=new Map<string,number[]>()
  rows.forEach((row,i)=>{
    const refs=row.source_ids
    if(Array.isArray(refs)&&refs.length>1)return
    const matches=suggest(row).filter(s=>s.reason==='原行已引用'||s.reason==='工具类型相符')
    if(matches.length!==1)return
    if(row.verification_status==='verified'&&row.trade_date&&Array.isArray(refs)&&refs.length)return
    const id=matches[0].id
    if(!groups.has(id))groups.set(id,[])
    groups.get(id)!.push(i+1)
  })
  return [...groups].map(([id,lines])=>({id,lines}))
}
