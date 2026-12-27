import type { HorizonSummary } from './observations'
import type { Snapshot } from './portfolio'
export type PeriodKind='week'|'month'
export interface SeriesItem {
  series_id:string;name:string;listed_days:number;covered_days:number;expected_days:number|null;
  conflict_days:string[];observed_return_pct:string|null;period_return_pct:string|null;
  positive_days:number;negative_days:number;status:string
}
export interface SeriesSummary {series_count:number;complete_count:number;items:SeriesItem[];truncated:boolean}
export interface FlowTotal {
  covered_days:number;expected_days:number|null;scope:string|null;method:string|null;
  observed_sum_cny:string|null;period_sum_cny:string|null;status:string
}
export interface Day {
  trade_date:string;version:number|null;saved_at:string|null;conclusion:string;conclusion_quality:string;
  funds:{scope:string|null;method:string|null;turnover_cny:string|null;net_inflow_cny:string|null};
  sentiment:Record<string,number|null>;portfolio:Snapshot|null
}
export interface PeriodEvent {
  report_date:string;version:number;row_index:number;quality:string;title:string;summary:string;
  published_at:string;market:string|null;code:string|null;url:string
}
export interface PeriodReport {
  kind:PeriodKind;start_date:string;end_date:string;elapsed_through:string|null;as_of:string;period_finished:boolean;
  coverage:{calendar_complete:boolean;elapsed_calendar_days:number;known_trading_days:number;expected_trading_days:number|null;
    archived_days:number;missing_report_dates:string[];unknown_calendar_dates:string[];
    excluded_reports:{trade_date:string;version:number;reason:string}[];complete:boolean};
  quality:Record<string,Record<string,number>>;daily:Day[];indices:SeriesSummary;sectors:SeriesSummary;
  funds:Record<'turnover_cny'|'net_inflow_cny',FlowTotal>;
  portfolio:{first_snapshot:Snapshot|null;last_snapshot:Snapshot|null;daily_pnl_covered_days:number;
    observed_snapshot_daily_pnl_cny:string|null;period_snapshot_daily_pnl_cny:string|null;
    ledger:{initialized:boolean;buy_count:number;sell_count:number;opening_count:number;fees_cny:string|null;realized_pnl_cny:string|null}};
  dragon_tiger:{covered_days:number;expected_days:number|null;complete:boolean;entry_count:number|null;unique_stocks:number|null;
    stock_day_count:number|null;items:{market:string;code:string;name:string;dates:string[];appearance_days:number;entries:number}[];truncated:boolean};
  events:Record<string,{archived_items:number;items:PeriodEvent[];truncated:boolean}>;
  observations:Record<string,Record<string,HorizonSummary>>;
  policy:{daily_versions:string;opinions:string;price_followup_through:string|null;ai_generated:boolean;external_calls:boolean}
}
export const statusLabels:Record<string,string>={complete:'覆盖完整',partial:'覆盖不足',missing:'无有效数据',definition_conflict:'统计口径冲突',report_missing:'日报缺失'}
export const flowLabels:Record<'turnover_cny'|'net_inflow_cny',string>={turnover_cny:'市场成交额',net_inflow_cny:'资金净流入'}
export function pct(v:string|null|undefined){return v==null?'—':(Number(v)>0?'+':'')+Number(v).toFixed(2)+'%'}
export function safeUrl(value:string){try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)?u.href:''}catch{return ''}}

export function coverageRate(archived:number,expected:number|null){
  if(expected===null)return '日历待核实'
  if(!expected)return '暂无应报交易日'
  return '覆盖率 '+(100*archived/expected).toFixed(1)+'%'
}
