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
  'sh_turnover_cny', 'sz_turnover_cny', 'bj_turnover_cny', 'turnover_change_cny', 'change_amount_cny',
  'buy_top5_cny', 'sell_top5_cny', 'buy_amount_cny', 'sell_amount_cny', 'net_amount_cny',
  'ice_stock_prior_session_margin_balance', 'ice_stock_prior_session_margin_net_repayment',
  'ice_stock_current_margin_balance', 'margin_balance_cny', 'margin_net_repayment_cny',
  'main_net_inflow_cny', 'net_inflow', 'net_inflow_cny', 'period_sum_cny', 'observed_sum_cny'
])
const cashFields = new Set(['market_value', 'daily_pnl', 'unrealized_pnl', 'realized_pnl'])
const priceFields = new Set([
  'open', 'high', 'low', 'close', 'base_close', 'target_close', 'event_close', 'prev_close',
  'price', 'last_price', 'open_price', 'high_price', 'low_price', 'prev_price', 'cancel_price', 'close_price', 'pre_close',
  'price_change', 'unit_price_cny', 'price_cny'
])
const costFields = new Set(['unit_cost', 'cost_price', 'avg_cost', 'broker_reported_diluted_cost'])
const rising = new Set(['up_count', 'advance_count', 'limit_up_count', 'non_st_limit_up_count', 'limit_up_pool_count', 'rise_5pct_count', 'positive_days'])
const falling = new Set(['down_count', 'decline_count', 'limit_down_count', 'non_st_limit_down_count', 'limit_down_pool_count', 'drop_5pct_count', 'negative_days'])
const quantities = new Set([
  'volume_shares', 'excluded_count', 'limit_break_count', 'broken_limit_up_count', 'open_board_count',
  'touched_limit_up_count', 'first_board_count', 'continuous_board_count', 'max_consecutive_boards',
  'consecutive_boards', 'board_count', 'quantity', 'available_qty', 'broken_limit_count', 'ending_quantity', 'ledger_quantity', 'archive_quantity', 'quantity_difference', 'volume',
  'share_count', 'stock_count', 'flat_count', 'unchanged_count', 'org_buy_count', 'org_sell_count',
  'position_count', 'entry_count', 'stock_day_count', 'bar_count', 'fill_count', 'blocked_count',
  'closed_trades', 'winning_trades', 'losing_trades', 'flat_trades', 'buy_count', 'sell_count', 'opening_count'
])
const indexChanges = new Set(['pct_change', 'change_pct', 'price_change_ratio_pct'])
const percentages = new Set([
  'buy_one_concentration_pct', 'sell_one_concentration_pct',
  'net_pct_of_turnover', 'institution_net_pct_of_turnover', 'net_to_turnover_pct',
  'turnover_pct', 'turnover_sh_sz_change_pct', 'turnover_change_pct', 'weight_pct', 'allocation_pct',
  'top_one_pct', 'top_three_pct', 'mean_change_pct', 'return_pct', 'period_return_pct',
  'observed_return_pct', 'total_return_pct', 'realized_return_pct', 'unrealized_pnl_pct',
  'hit_rate_pct', 'win_rate_pct', 'drawdown_pct', 'max_drawdown_pct', 'contribution_pct',
  'amplitude_pct', 'break_rate_pct', 'limit_up_break_pct', 'turnover_rate_pct', 'median_change_pct',
  'turnover_sh_sz_bj_change_pct', 'broken_limit_rate_pct', 'seal_rate_pct', 'non_st_seal_rate_pct', 'amount_change_pct'
])
const signedMeasure = /(?:^|_)(?:pnl|cycle_realized|change|change_amount|daily_price_difference|return|contribution|net_buy|net_amount|net_spread|net_inflow|institution_net|net_to_turnover|net_pct_of_turnover|cost_difference)(?:_pct|_cny)?$/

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

// Round decimal text directly so binary floating point cannot turn 1.005 into 1.00.
// Tiny nonzero changes must remain distinguishable from a flat session.
function percentText(whole: string, fraction: string) {
  const hundredths = BigInt(whole + fraction.padEnd(2, '0').slice(0, 2)) + (fraction[2] >= '5' ? 1n : 0n)
  if (!hundredths && /[1-9]/.test(fraction)) return '0.' + fraction.replace(/0+$/, '')
  return grouped(String(hundredths / 100n)) + '.' + String(hundredths % 100n).padStart(2, '0')
}

const cnyUnits = new Set<unknown>(['元', '人民币元', 'CNY', 'RMB'])
const percentUnits = new Set<unknown>(['%', 'percent'])
const quantityUnits = new Set<unknown>(['股', '份', 'shares'])

// In a mixed row the shared unit may describe a change, a price or a share
// count. Only echo it beside a conflicting raw value of the matching kind.
const monetaryUnits = new Set([...cnyUnits, '万元', '亿元', '万亿元', 'USD', 'HKD'])
const changeUnits = new Set([...percentUnits, '％', 'ratio', 'fraction', 'basis points', '基点'])
export function rawFieldUnit(row: Record<string, unknown>, key: string) {
  const explicit = key + '_unit'
  if (explicit in row) return typeof row[explicit] === 'string' ? row[explicit] : ''
  const unit = row.unit
  if (typeof unit !== 'string') return ''
  if (turnoverFields.has(key) && monetaryUnits.has(unit)) return unit
  if (indexChanges.has(key) && changeUnits.has(unit)) return unit
  return ''
}

// JSON numbers may be serialized in exponential notation. A supplied string
// must still match the original decimal-only contract.
export function decimalText(value: number | bigint | string) {
  const raw = String(value)
  const scientific = typeof value === 'number' && raw.match(/^(-?)(\d)\.?(\d*)e-(\d+)$/)
  return scientific
    ? scientific[1] + '0.' + '0'.repeat(Number(scientific[4]) - 1) + scientific[2] + scientific[3] : raw
}

export function isEtfQuote(row?: Record<string, unknown>) {
  if (!row) return false
  const type = row.asset_type ?? row.security_type ?? row.type
  if (typeof type === 'string' && type.trim()) return type.trim().toLowerCase() === 'etf'
  return typeof row.name === 'string' && /(?:^|[^a-z])ETF(?![a-z])/i.test(row.name)
}

// Prefer the instrument selected in the ledger, then matching archived
// evidence. A bare numeric code is never enough to infer the asset class.
export function quoteContext(stock: {market:string; code:string; name:string; asset_type?:string},
    entries: {data:Record<string,unknown>}[] = []) {
  const rows = entries.map(e => e.data)
    .filter(r => r.market === stock.market && r.code === stock.code)
  const evidence = rows.find(r => r.asset_type || r.security_type)
  const asset_type = stock.asset_type ?? evidence?.asset_type ?? evidence?.security_type
    ?? rows.find(r => typeof r.type === 'string' && r.type.toLowerCase() === 'etf')?.type
  return { asset_type, name: stock.name || rows.find(r => typeof r.name === 'string' && r.name.trim())?.name }
}

// Grouping and display must agree about field-level units before comparing aliases.
export function financeUnitCompatible(row: Record<string, unknown>, key: string) {
  const field = key.replace(/_approx$/, '')
  const specific = key + '_unit' in row ? key + '_unit' : field + '_unit'
  // Match the chart's strict checks across all aliases for the same change.
  if (indexChanges.has(field)) {
    return ['unit', 'pct_change_unit', 'change_pct_unit', 'price_change_ratio_pct_unit', specific]
      .every(k => !(k in row) || percentUnits.has(row[k]))
  }
  const percent = percentages.has(field)
  const allowed = percent ? percentUnits : cnyUnits
  if (specific in row) return allowed.has(row[specific])
  if (!('unit' in row) || allowed.has(row.unit)) return true
  if (quantityUnits.has(row.unit) && 'quantity' in row) return true

  // Quotes can use the shared unit for price change. Never interpret a standalone
  // turnover percentage as yuan: require an explicit currency field on the row.
  const yuan = field.endsWith('_cny') || (field === 'turnover' && (row.turnover_cny != null || row.amount_cny != null))
  return yuan && percentUnits.has(row.unit) && [...indexChanges].some(k => row[k] != null)
}

const volumeUnits=new Map(Object.entries({shares:'股',units:'份',lots:'手',股:'股',份:'份',手:'手',万股:'万股',万份:'万份'}))
function volumeSuffix(field:string,row:Record<string, unknown>) {
  const key=field+'_unit'
  if (!Object.hasOwn(row,key)) return field==='volume_shares'?' 股':'（单位未注明）'
  const unit=row[key]
  const label=typeof unit==='string' && volumeUnits.get(unit)
  if(!label || (field==='volume_shares' && !['股','份'].includes(label))
    || (label==='手' && 'lot_size' in row && row.lot_size!==100))return '（单位待核对）'
  return ' '+label
}

export function formatFinance(key: string, value: unknown, row?: Record<string, unknown>): FinanceDisplay | undefined {
  if (typeof value !== 'string' && typeof value !== 'bigint' && typeof value !== 'number') return
  const raw = String(value)
  // Never strip a supplied unit, parse an identifier or coerce arbitrary prose to a number.
  const decimal = decimalText(value)
  if (decimal.length > 96 || !/^[+-]?\d+(?:\.\d+)?$/.test(decimal)) return
  const field = key.replace(/_approx$/, '')
  const percent = indexChanges.has(field) || percentages.has(field)
  const turnover = turnoverFields.has(field)
  const cash = turnover || field.endsWith('_cny') || cashFields.has(field)
  const price = priceFields.has(field)
  if (!(cash || percent || price || costFields.has(field) || quantities.has(field) || rising.has(field) || falling.has(field))) return
  if (row && (cash || percent) && !financeUnitCompatible(row, key)) return
  const [whole, fraction = ''] = decimal.replace(/^[+-]/, '').split('.')
  const digits = whole.replace(/^0+(?=\d)/, '')
  const zero = !/[1-9]/.test(decimal)
  const negative = raw.startsWith('-') && !zero
  const signed = indexChanges.has(field) || signedMeasure.test(field)
  const prefix = zero ? '' : negative ? '-' : signed || raw.startsWith('+') ? '+' : ''
  let tone: FinanceDisplay['tone'] = ''
  if (!zero) {
    if (rising.has(field)) tone = 'up'
    else if (falling.has(field) || field.endsWith('drawdown_pct')) tone = 'down'
    else if (signed) tone = negative ? 'down' : 'up'
  }
  let text = grouped(digits)
  if (turnover && digits.length > 4) {
    text = compact(digits)
  } else if (percent) {
    text = percentText(digits, fraction) + (field === 'contribution_pct' ? ' 个百分点' : '%')
  } else {
    const decimals = price
      ? fraction.replace(/0+$/, '').padEnd(isEtfQuote(row) ? 3 : 2, '0')
      : fraction
    if (decimals) text += '.' + decimals
    if (cash) text += ' 元'
    if (row && (field==='volume'||field==='volume_shares')) text+=volumeSuffix(field,row)
  }
  return { text: prefix + text, raw, tone }
}
