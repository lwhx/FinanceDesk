import type { ReportQuality } from './api'
import type { DailySection } from './marketSeries'

export const reasonLabels: Record<string, string> = {
  alias_conflict: '涨跌幅字段数值冲突',
  invalid_unit: '涨跌幅单位应为 % 或 percent',
  wrong_day: '日期缺失或与交易日不符',
  invalid_value: '涨跌幅缺失或数值无效',
  duplicate_id: '序列标识重复，冲突行已排除',
  missing_id: '缺少稳定标识，无法参与统计',
  unverified_source: '缺少与交易日匹配的已核实来源',
  unverified: '记录未核实',
  missing_scope: '缺少统计范围 market_scope',
  invalid_turnover: '成交额缺失、格式无效或多个字段冲突',
  invalid_net_inflow: '净流入金额、口径或核实状态不满足统计条件',
  missing: '缺少同日已核实的未复权收盘价',
  conflict: '同一证券存在不同收盘价',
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
