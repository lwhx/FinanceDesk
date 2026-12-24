export interface Dataset {
 id:string;market:string;code:string;name:string;source:string;signal_basis:string;
 start_date:string;end_date:string;bar_count:number;created_at:string
}
export interface RunRecord {
 id:string;dataset_id:string;strategy:string;start_date:string;end_date:string;created_at:string;
 market:string;code:string;name:string
}
export interface Page<T>{items:T[];has_more:boolean}
export type Strategy = 'sma'|'breakout'|'buy_hold'
export const strategyLabels:Record<Strategy,string>={sma:'双均线', breakout:'通道突破', buy_hold:'买入持有'}
export type CurveRow=Pick<EquityRow,'trade_date'|'equity_cny'|'drawdown_pct'>
export interface PortfolioResult {
 equity:CurveRow[]
 metrics:Pick<Result['metrics'],'ending_equity_cny'|'total_return_pct'|'max_drawdown_pct'|'total_fees_cny'>&{residual_cash_cny:string}
 components:{run_id:string;market:string;code:string;strategy:Strategy;weight_pct:string;initial_cash_cny:string;
   ending_equity_cny:string;total_return_pct:string;contribution_pct:string;total_fees_cny:string;fill_count:number;blocked_count:number}[]
}
export interface RunParameters{
 strategy?:Strategy;
 dataset_id:string;start_date:string;end_date:string;fast_window:number;slow_window:number;
 initial_cash_cny:string;allocation_pct:string;commission_bps:string;minimum_commission_cny:string;
 sell_tax_bps:string;transfer_bps:string;slippage_bps:string
}
export interface EquityRow{
 trade_date:string;cash_cny:string;market_value_cny:string;equity_cny:string;quantity:number;
 mark_close_cny:string|null;mark_status:string;drawdown_pct:string;fast_ma:string|null;slow_ma:string|null
}
export interface Fill{
 trade_date:string;signal_date:string;side:'buy'|'sell';quantity:number;price_cny:string;
 gross_cny:string;fee_cny:string;realized_pnl_cny:string|null;cash_cny:string
}
export interface Blocked{trade_date:string;signal_date:string;side:'buy'|'sell';reason:string}
export interface Result{
 engine_version:string;parameters:RunParameters;dataset:{market:string;code:string;name:string;source:string;signal_basis:string;corporate_actions:string};
 metrics:{initial_cash_cny:string;ending_equity_cny:string;ending_cash_cny:string;ending_quantity:number;
 total_return_pct:string;max_drawdown_pct:string;realized_pnl_cny:string;unrealized_pnl_cny:string;
 total_fees_cny:string;fill_count:number;closed_trades:number;winning_trades:number;losing_trades:number;
 flat_trades:number;win_rate_pct:string|null;blocked_count:number;unexecuted_final_signal:string|null};
 equity:EquityRow[];fills:Fill[];blocked_orders:Blocked[];assumptions:Record<string,unknown>
}
export interface RunEnvelope{id:string;status?:string;result:Result}
export const reasonLabels:Record<string,string>={suspended:'停牌',open_blocked:'开盘不可成交',slippage_outside_limit:'滑点后超出涨跌停范围',insufficient_cash:'不足一手及费用',insufficient_cash_for_fees:'现金及卖出收入不足以支付费用',invalid_execution_price:'成交价格无效',no_position:'无可卖持仓'}
export const errors:Record<string,string>={backtest_period_mismatch:'请选择起止日期和交易日完全相同的记录。',backtest_allocation_too_small:'每份分配的资金至少为 0.01 元。',backtest_engine_changed:'回测引擎已更新，请重新运行单项策略。',backtest_calendar_missing:'历史区间缺少开闭市日历，请先导入完整日历。',backtest_bars_not_continuous:'行情日期与交易日历不一致，缺日、休市多余记录或未显式标记停牌。',backtest_range_too_long:'数据集时间范围过长。',backtest_insufficient_warmup:'策略所需的有效收盘数据不足。',backtest_dates_not_in_dataset:'开始及结束日期必须存在于数据集交易日中。',backtest_dataset_not_found:'数据集不存在。',invalid_backtest_csv:'CSV 列、值或行情口径无效，请对照导入模板。',validation_failed:'数据或参数校验失败，请检查格式、日期、证券类型、价格、涨跌停标记及费用。',backtest_run_not_found:'回测记录不存在。'}
export const csvHeader='trade_date,status,open,close,signal_close,limit_mode,limit_up,limit_down,buyable_open,sellable_open'
export function errorMessage(e:unknown){const s=e instanceof Error?e.message:'操作失败';return errors[s]||s}
