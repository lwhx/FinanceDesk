export interface HorizonResult {
  target_date:string|null; target_version:number|null; target_close:string|null; return_pct:string|null;
  direction_result:'match'|'opposite'|'flat'|null; score_reason:string|null; status:string
}
interface Conditional {
  status:string; op?:string;price?:string;within_days?:number;cancel_price?:string
  event_date?:string;event_close?:string;missing_date?:string|null;results?:Record<string,HorizonResult>
}
interface Performance {mode:string;direction:string;horizon:number;match:number;opposite:number;flat:number;total:number;mean_change_pct:string;hit_rate_pct:string|null}
export interface Observation {
  condition_check?:Conditional
  id:string; origin_date:string; origin_version:number; row_index:number; generated_at:string; saved_at:string;
  type:'stock'|'sector'|'event'; market:string|null; code:string|null; name:string; direction:string; timing:string;
  reason:string; trigger:string; invalidation:string; base_close:string|null; base_price_status:string;
  base_price_version:number|null; origin_quality:string; results:Record<string,HorizonResult>
}
export interface HorizonSummary {
  total:number; evaluated:number; not_due:number; missing:number; unsupported:number;
  match:number; opposite:number; flat:number; not_scored:number; hit_rate_pct:string|null
}
export interface Verification {
  performance:Performance[];condition_counts:Record<string,number>
  kind:string; start_date:string; end_date:string; as_of:string; effective_as_of:string; horizons:number[];
  report_count:number; total:number; offset:number; limit:number; has_more:boolean;
  items:Observation[]; summary:Record<string,HorizonSummary>
}
export const horizonLabels:Record<string,string>={
  evaluated:'已统计',not_due:'未到期',calendar_missing:'缺交易日历',unsupported:'暂不支持',
  base_calendar_invalid:'基准日日历异常',base_price_missing:'缺基准价',base_price_conflict:'基准价冲突',base_not_due:'基准日未结束',
  target_price_missing:'缺目标日价格',target_price_conflict:'目标价冲突'
}
export const directionLabels:Record<string,string>={bullish:'看涨',bearish:'看跌',neutral:'中性',unspecified:'未明确'}
export const timingLabels:Record<string,string>={on_time:'按时归档',late:'回顾性归档',calendar_unknown:'时点待核实',timestamp_unknown:'时间戳无效'}
export const scoreLabels:Record<string,string>={match:'方向一致',opposite:'方向相反',flat:'持平'}
export const scoreReasonLabels:Record<string,string>={archive_not_prospective:'非事前归档，不评分',direction_unspecified:'未明确涨跌方向，不评分',conditional_or_unspecified:'条件性或未声明无条件，不评分'}
export function minusDays(day:string,days:number){const d=new Date(day+'T00:00:00Z');d.setUTCDate(d.getUTCDate()-days);return d.toISOString().slice(0,10)}
