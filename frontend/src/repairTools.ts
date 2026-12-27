import {sessions} from './marketSessions.ts'
import type {ReportKey} from './recheck'
type Source={symbols?:string[];security_type?:string;price_basis?:string;id:string;provider:string;tool:string;acquired_at:string;data_date:string;status:string}
type Row=Record<string,unknown>
// Keep in sync with backend/source_match.py. The server repeats all checks.
const dragon=/dragon_?(?:and_?)?tiger|long_?hu_?bang|(?:^|_)lhb(?:_|$)|龙虎榜/i
const toolName=(s:Source)=>s.tool.replace(/[-.\s]+/g,'_')
export function purpose(s:Source){
  const tool=toolName(s)
  if(dragon.test(tool)||/margin_?(?:trad|financ|lend|balance)|securities_?lending|financing_?(?:and_?)?(?:securities|balance)|asset_?(?:allocation|composition|distribution)|fund_?(?:allocation|holdings)|融资融券|两融|融资余额|融券余额|资产配置/i.test(tool))return 'other'
  if(/special_data|backtest|constituents?|catalog|valuations?|managers?|profile|ipo_|diagnostics|tickers?|quota_|offerings?|fund_(?:portfolio|holders|indicators|performance|companies)|龙虎榜|持有人|基金经理|成分股|涨停池|估值|研判|交易日历/i.test(tool))return 'other'
  if(s.price_basis==='nav'||/news|announc|disclos|notices?|bulletin|filings?|calendar|research|reports?|financial|fundamental|balance_sheet|income_statement|cash_flow|earnings|dividend|headlines?|flash|opinion|sentiment|corporate_action|fund_flow|money_flow|新闻|资讯|公告|披露|快讯|日历|财务|财报|研报|业绩|分红|资金流|舆情|(^|[^a-z])nav([^a-z]|$)|net_asset_value|净值/i.test(tool))return 'other'
  if(/portfolio|holdings?|positions?|ledger|持仓|账本/i.test(tool))return 'position'
  if(/sectors?|industr(y|ies)|boards?|concept|板块|行业|概念/i.test(tool))return 'sector'
  if(/index|indices|指数/i.test(tool))return 'index'
  if(/fund|基金|etf/i.test(tool))return 'fund'
  if(/a_share|stock|equity|股票|个股/i.test(tool))return 'stock'
  if(/prices?|quote|market_snapshot|kline|ohlc|行情|收盘/i.test(tool))return 'quote'
  return 'legacy'
}
export const purposeLabel = {
  other:'非行情用途',position:'持仓',sector:'板块',index:'指数',fund:'基金',stock:'股票',
  quote:'通用行情',legacy:'用途待核实'
}
export function sourceFits(section:string,row:Row,s:Source){
  if(section==='dragon_tiger_list')return dragon.test(toolName(s))&&!/news|announc|新闻|公告/i.test(s.tool)||purpose(s)==='legacy'
  if(!['market_indices','sector_rankings','stock_daily','portfolio_snapshot'].includes(section))return true
  const symbol=String(row.market??'')+String(row.code??'')
  if(s.symbols&&!s.symbols.includes(symbol))return false
  const role=purpose(s)
  if(['market_indices','sector_rankings'].includes(section))
    return (!s.security_type||s.security_type==='index')&&(['legacy','index','quote'].includes(role)||section==='sector_rankings'&&role==='sector')
  if(['other','sector','index'].includes(role)||s.security_type==='index'||role==='position'&&section!=='portfolio_snapshot')return false
  const kinds=[s.security_type,role]
  if(kinds.includes('stock')&&(kinds.includes('fund')||/^(SH5|SZ1[568])/.test(symbol))||
    kinds.includes('fund')&&/^(SH[69]|SZ[023]|BJ[489])/.test(symbol))return false
  return !s.price_basis||s.price_basis===row.price_basis
}
function explanation(section:string,row:Row,s:Source){
  if(['stock_daily','portfolio_snapshot'].includes(section)&&row.code&&!s.symbols)return '代码范围未声明，请人工核实'
  if(section==='dragon_tiger_list')return dragon.test(toolName(s))?'工具类型相符':'仅日期和模块相符'
  if(purpose(s)==='legacy'||section==='portfolio_snapshot'&&purpose(s)!=='position')return '仅日期和模块相符'
  return '工具类型相符'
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
  return valid.map(s=>({...s,reason:explanation(section,row,s)}))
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

// Resolve the entire request, never silently drop one id or replace existing references.
export function selectionIssue(section:string,row:Row,ids:string[],choices:Source[]){
  if(!ids.length)return '尚未选择来源'
  const allowed=new Map(choices.map(c=>[c.id,c]))
  if(ids.some(id=>!allowed.has(id)))return '来源不可用，请核对用途、证券、日期和价格口径'
  if(Array.isArray(row.source_ids)&&row.source_ids.length&&
    (ids.length!==row.source_ids.length||row.source_ids.some((id,i)=>id!==ids[i])))return '须保留原行全部来源及顺序'
  if(['stock_daily','portfolio_snapshot'].includes(section)&&row.close!=null){
    if(row.price_basis!=='unadjusted')return '请在完整修订稿中核实未复权口径'
    if(ids.every(i=>purpose(allowed.get(i)!)==='position'))return '仅凭持仓记录无法确认收盘价'
  }
  return ''
}

export function groupedRows(groups:{id:string;lines:number[]}[]){
  return groups.flatMap(g=>g.lines.map(n=>({n,id:g.id}))).sort((a,b)=>a.n-b.n)
}

export type EvidenceIdentity=Omit<ReportKey,'version'>&{version:number|null;is_test?:boolean;preview?:boolean;base_version?:number}
export function exportIdentity(id:EvidenceIdentity){
  const {trade_date,report_type,version}=id
  const revision=id.base_version==null?{}:{base_version:id.base_version,projected_version:id.base_version+1}
  const report=[trade_date,report_type,version==null?(id.base_version?'from-v'+id.base_version:'unversioned'):'v'+version,
    id.is_test&&'test',id.preview&&'preview'].filter(Boolean).join('-')
  return {report,trade_date,report_type,version,...revision,is_test:!!id.is_test,preview:!!id.preview}
}
