import type { ReportQuality } from './api'
import type { DailySection } from './marketSeries'

export const reasonLabels: Record<string, string> = {
  missing_row_evidence:'缺少明确的行级证据',
  placeholder_source:'来源编号、提供方或工具名称含占位内容，请核对原始来源',
  placeholder:'正文只有占位符，请提供实际结论或复盘正文',no_verified_content:'至少需要一个有有效内容和来源的已核实模块',only_empty_verified:'已核实模块均无有效内容',
  duplicate_source:'模块来源编号重复，请核实后去重', empty_body:'缺少市场结论或 AI 复盘正文', no_sources:'缺少数据来源',
  alias_conflict: '涨跌幅字段数值冲突',
  invalid_unit: '涨跌幅单位应为 % 或 percent',
  wrong_day: '日期缺失或与交易日不符',
  invalid_value: '涨跌幅缺失或数值无效',
  duplicate_id: '序列标识重复，冲突行已排除',
  missing_id: '缺少稳定标识，无法参与统计',
  unverified_source: '缺少与交易日匹配的已核实来源',
  unverified: '记录未核实',
  missing_scope: '缺少或无法识别统计范围',
  invalid_count: '涨跌家数需要非负整数',
  count_conflict: '同一指标的家数字段数值冲突',
  invalid_amount_unit: '资金金额单位应为人民币元',
  invalid_turnover: '成交额缺失、格式无效或多个字段冲突',
  invalid_net_inflow: '净流入金额、口径或核实状态不满足统计条件',
  missing: '缺少同日已核实的未复权收盘价',
  conflict: '同一证券存在不同收盘价',
  invalid_symbol: '缺少市场或六位证券代码',
  invalid_basis: '收盘价需要明确标为未复权 unadjusted',
  calendar_closed: '当前交易日历为休市，原始记录不计入统计或估值',
  calendar_unknown: '交易日历缺失，原始记录不计入统计或估值',
  invalid_source_time: '来源时间早于当日行情起点、晚于报告生成，或生成时间与归档时点不符',
  invalid_close_time: '来源取得时间或报告生成时间不符合收盘及归档时点要求',
  invalid_volume_unit: '成交量单位缺失或无法确认',
  invalid_volume: '成交量无法准确换算为有效的整数股或份',
  volume_conflict: '同一证券成交量不一致，已排除争议成交量',
  incomplete_ohlc: '开盘、最高、最低价未同时提供',
  invalid_ohlc: '单行价格无效，或开盘价、收盘价超出当日高低价范围',
  ohlc_conflict: '同一证券多条有效报价的开盘价、最高价或最低价冲突',
  supplement_conflict: '与同日已补录行情冲突',
  invalid_close: '收盘价缺失，或不是大于 0、不超过 100 万且至多四位小数的价格',
  invalid_quantity: '持仓核对需要非负整数数量',
  duplicate_symbol: '持仓快照内同一证券只能出现一次',
  partial_list: '龙虎榜仅部分核实，未计入周月报覆盖天数',
  partial_snapshot: '部分核实的记录可用于独立报价，不能据此核对整份持仓',
  missing_method: '缺少有效的净流入口径',
  invalid: '持仓数量、日期或核实状态不满足核对条件',
}

export function chartSummary(quality: ReportQuality, section: DailySection) {
  const { usable, total } = quality.statistics[section]
  if (!total) return '本期报告未收录这类记录'
  const rows = quality.rows?.[section]
  const alias = rows?.alias_count ? ' · 兼容字段 ' + rows.alias_count + ' 条' : ''
  const counts = '可统计 ' + usable + ' / ' + total + ' 条' + alias
  if (usable === total) return counts
  const reasons = Object.entries(rows?.reasons ?? {})
    .filter(([key,n]) => reasonLabels[key] && n > 0)
    .sort((a,b) => b[1] - a[1])
    .map(([key,n]) => n + ' 条' + reasonLabels[key])
  if (!reasons.length) {
    for (const code of quality.warnings) {
      const [key, reason] = code.split('.')
      if (section === key && reasonLabels[reason]) reasons.push(reasonLabels[reason])
    }
  }
  return [counts, ...reasons.slice(0,2)].join(' · ')
}

// Raw coordinates stay zero-based in the API. The report view uses one-based row numbers.
export function rowRanges(indices:number[]) {
  const groups:string[] = []
  for (let i = 0; i < indices.length; i++) {
    const first = indices[i] + 1
    while (i+1 < indices.length && indices[i+1] === indices[i]+1) i++
    const last = indices[i] + 1
    groups.push(first === last ? String(first) : first+'–'+last)
  }
  return groups.join('、')
}
