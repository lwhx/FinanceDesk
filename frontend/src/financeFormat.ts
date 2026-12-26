// Display only. Keep the archive, chart inputs, calculations and exports in their original units.
export interface FinanceDisplay {
  text: string
  raw: string
  tone: 'up' | 'down' | ''
}

const turnoverFields = new Set([
  'turnover', 'turnover_sh_sz', 'turnover_sh_sz_bj', 'turnover_sh_sz_bj_cny', 'turnover_sh_sz_cny',
  'turnover_cny', 'amount', 'amount_cny', 'buy_amount', 'sell_amount',
  'net_amount', 'buy_cny', 'sell_cny', 'net_buy_cny', 'institution_net_cny', 'institution_net_amount',
  'main_net_inflow_cny', 'net_inflow', 'net_inflow_cny', 'period_sum_cny', 'observed_sum_cny'
])
const cashFields = new Set(['market_value', 'daily_pnl', 'unrealized_pnl', 'realized_pnl'])
const priceFields = new Set([
  'open', 'high', 'low', 'close', 'base_close', 'target_close', 'event_close', 'prev_close',
  'price', 'last_price', 'open_price', 'high_price', 'low_price', 'prev_price', 'cancel_price', 'close_price', 'pre_close',
  'price_change', 'unit_cost', 'cost_price', 'avg_cost', 'broker_reported_diluted_cost'
])
const rising = new Set(['up_count', 'advance_count', 'limit_up_count', 'rise_5pct_count', 'positive_days'])
const falling = new Set(['down_count', 'decline_count', 'limit_down_count', 'drop_5pct_count', 'negative_days'])
const quantities = new Set([
  'quantity', 'available_qty', 'broken_limit_count', 'ending_quantity', 'ledger_quantity', 'archive_quantity', 'quantity_difference', 'volume',
  'share_count', 'stock_count', 'flat_count', 'unchanged_count', 'org_buy_count', 'org_sell_count',
  'position_count', 'entry_count', 'stock_day_count', 'bar_count', 'fill_count', 'blocked_count',
  'closed_trades', 'winning_trades', 'losing_trades', 'flat_trades', 'buy_count', 'sell_count', 'opening_count'
])
const indexChanges = new Set(['pct_change', 'change_pct', 'price_change_ratio_pct'])
const percentages = new Set([
  'net_pct_of_turnover', 'institution_net_pct_of_turnover', 'net_to_turnover_pct',
  'turnover_pct', 'turnover_sh_sz_change_pct', 'turnover_change_pct', 'weight_pct', 'allocation_pct',
  'top_one_pct', 'top_three_pct', 'mean_change_pct', 'return_pct', 'period_return_pct',
  'observed_return_pct', 'total_return_pct', 'realized_return_pct', 'unrealized_pnl_pct',
  'hit_rate_pct', 'win_rate_pct', 'drawdown_pct', 'max_drawdown_pct', 'contribution_pct',
  'amplitude_pct', 'break_rate_pct', 'limit_up_break_pct', 'turnover_rate_pct', 'median_change_pct',
  'turnover_sh_sz_bj_change_pct', 'broken_limit_rate_pct'
])
const signedMeasure = /(?:^|_)(?:pnl|cycle_realized|change|return|contribution|net_buy|net_amount|net_spread|net_inflow|institution_net|net_to_turnover|net_pct_of_turnover|cost_difference)(?:_pct|_cny)?$/

function grouped(digits: string) {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

const units = ['元', '万元', '亿元', '万亿元']
function compact(whole: string) {
  // Decimal strings may exceed Number.MAX_SAFE_INTEGER. Round only the scaled display.
  let unit = Math.min(units.length - 1, Math.floor((whole.length - 1) / 4))
  const divisor = 10000n ** BigInt(unit)
  let rounded = (BigInt(whole) * 100n + divisor / 2n) / divisor
  if (rounded === 1000000n && unit + 1 < units.length) {
    unit++
    rounded = 100n
  }
  return grouped(String(rounded / 100n)) + '.' + String(rounded % 100n).padStart(2, '0') + ' ' + units[unit]
}

export function formatFinance(key: string, value: unknown, row?: Record<string, unknown>): FinanceDisplay | undefined {
  if (typeof value !== 'string' && typeof value !== 'number') return
  const raw = String(value)
  // Never strip a supplied unit, parse an identifier or coerce arbitrary prose to a number.
  // JavaScript stringifies small numeric changes such as 0.00000001 using exponential notation.
  const scientific = typeof value === 'number' && raw.match(/^(-?)(\d)\.?(\d*)e-(\d+)$/)
  const decimal = scientific
    ? scientific[1] + '0.' + '0'.repeat(Number(scientific[4]) - 1) + scientific[2] + scientific[3] : raw
  if (decimal.length > 96 || !/^[+-]?\d+(?:\.\d+)?$/.test(decimal)) return
  const percent = indexChanges.has(key) || percentages.has(key)
  const turnover = turnoverFields.has(key)
  const cash = turnover || key.endsWith('_cny') || cashFields.has(key)
  if (!(cash || percent || priceFields.has(key) || quantities.has(key) || rising.has(key) || falling.has(key))) return

  if (row && cash) {
    const unit = row[key + '_unit'] ?? row.unit
    if (unit != null && (typeof unit !== 'string' || !['元', '人民币元', 'CNY', 'RMB'].includes(unit))) return
  }
  if (row && percent && !indexChanges.has(key)) {
    const unit = row[key + '_unit'] ?? row.unit
    if (unit != null && unit !== '%' && unit !== 'percent') return
  }
  if (row && indexChanges.has(key)) {
    for (const unit of ['unit', 'pct_change_unit', 'change_pct_unit', 'price_change_ratio_pct_unit']) {
      if (unit in row && row[unit] !== '%' && row[unit] !== 'percent') return
    }
  }
  const [whole, fraction] = decimal.replace(/^[+-]/, '').split('.')
  const digits = whole.replace(/^0+(?=\d)/, '')
  const zero = !/[1-9]/.test(decimal)
  const negative = raw.startsWith('-') && !zero
  const signed = indexChanges.has(key) || signedMeasure.test(key)
  const prefix = zero ? '' : negative ? '-' : signed || raw.startsWith('+') ? '+' : ''
  let tone: FinanceDisplay['tone'] = ''
  if (!zero) {
    if (rising.has(key)) tone = 'up'
    else if (falling.has(key) || key.endsWith('drawdown_pct')) tone = 'down'
    else if (signed) tone = negative ? 'down' : 'up'
  }
  let text = grouped(digits)
  if (turnover && digits.length > 4) {
    text = compact(digits)
  } else if (percent) {
    text += '.' + (fraction ?? '').padEnd(2, '0') + (key === 'contribution_pct' ? ' 个百分点' : '%')
  } else {
    if (fraction) text += '.' + fraction
    if (cash) text += ' 元'
  }
  return { text: prefix + text, raw, tone }
}
