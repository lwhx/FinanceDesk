export interface Trade {
  asset_type:'stock'|'etf'; industry:string; id:number; client_id:string; trade_date:string; trade_time:string; market:string; code:string; name:string;
  side:'opening'|'buy'|'sell'; quantity:number; unit_price_cny:string; fee_cny:string; note:string;
  created_at:string; voided_at:string|null; void_reason:string|null
}
export interface TradePage {items:Trade[];has_more:boolean}
export interface Position {
  asset_type:'stock'|'etf';industry:string;net_unit_cost_cny:string;weight_pct:string|null; price_source:string|null
  market:string;code:string;name:string;quantity:number;cost_cny:string;average_cost_cny:string;
  close:string|null;price_status:string;market_value_cny:string|null;unrealized_pnl_cny:string|null;realized_pnl_cny:string
}
export interface Comparison {market:string;code:string;ledger_quantity:number;archive_quantity:number;difference:number;status:string}
interface Bucket {label:string;weight_pct:string;market_value_cny:string}
export interface Ledger {
  calendar_status:'open'|'closed'|'unknown'
  exposure:{top_one_pct:string|null;top_three_pct:string|null;by_type:Bucket[];by_industry:Bucket[]}
  intraday:{net_spread_cny:string|null;items:{market:string;code:string;first_side:string;quantity:number;fee_cny:string;net_spread_cny:string}[]}
  as_of:string;report_version:number|null;ledger_initialized:boolean;valuation_date:string|null;
  positions:Position[];valuation_coverage:{priced:number;total:number};totals:Record<string,string|null>;
  archive_comparison:{status:string;rows:Comparison[]}
}
export interface Snapshot {
  calendar_status?:'open'|'closed'|'unknown'
  trade_date:string;version:number;status:string;positions:number|null;
  market_value_cny:string|null;unrealized_pnl_cny:string|null;daily_pnl_cny:string|null
}
export function tradeDefaults(today:string, openingDate?:string) {
  if(openingDate) return {side:'opening',day:openingDate,clock:'00:00:00'} as const
  return {side:'buy',day:today,clock:'09:30:00'} as const
}
export const sideLabels={opening:'期初持仓',buy:'买入',sell:'卖出'}
export const ledgerErrors:Record<string,string>={
  asset_type_conflict:'同一市场与代码已有不同证券类型，请核对先前记录。',
  insufficient_shares:'持仓数量不足，或变更会导致后续交易出现负持仓。',
  opening_must_be_first:'期初持仓必须是该股票最早的一条有效记录。',
  calendar_missing:'交易日历缺失，请先在系统管理导入已核实日期。',
  market_closed:'该日期不是已确认的交易日。',
  client_id_conflict:'该请求编号已被其他交易使用，请刷新记录后重试。',
  already_voided:'该交易已作废，请刷新记录。',
  trade_not_found:'交易记录不存在。',
  validation_failed:'录入格式不正确，请检查日期、时间、代码、数量、价格及费用。',
  version_not_found:'所选日报版本不存在。',
  login_required:'登录已失效，请重新登录。',
  future_date:'不能选择未来日期。'
}
export function errorText(e:unknown){const s=e instanceof Error?e.message:'操作失败';return ledgerErrors[s]||s}
export function beijingToday(){
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date())
  const get=(type:string)=>parts.find(p=>p.type===type)?.value||''
  return get('year')+'-'+get('month')+'-'+get('day')
}
export function amount(value:string|number|null|undefined){if(value==null)return '—';const s=String(value);const [whole,fraction]=s.split('.');return whole.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(fraction===undefined?'':'.'+fraction)}
export function pnlClass(value:string|null|undefined){return value==null?'':Number(value)>0?'up':Number(value)<0?'down':''}
