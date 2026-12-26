import type { MarketSession } from './marketSessions'

export type Submission = {
  at: number | null
  source: 'mcp' | 'manual' | 'scheduled' | 'unknown'
  status: 'created' | 'updated' | 'duplicate' | 'rejected' | 'conflict' | 'error'
  version: number | null
  error_code: string | null
}
export type Delivery = {
  status: string
  attempts?: number
  total_requests?: number
  manual_retries?: number
  last_error?: string | null
  next_attempt?: number | null
  created_at?: number | null
  finished_at?: number | null
  can_retry: boolean
  id?: number | null
}
export type Slot = {
  trade_date: string
  report_type: MarketSession
  calendar: 'open' | 'closed' | 'unknown'
  state: 'archived' | 'waiting' | 'missing' | 'rejected' | 'test_only' | 'closed' | 'calendar_unknown'
  overdue: boolean
  planned: string
  deadline: string
  monitor_enabled: boolean
  version: number | null
  archived_at: number | null
  last_test_at: number | null
  submission: Submission | null
  delivery: Delivery | null
}
export type PublicationData = {
  today: string
  now: number
  timezone: string
  start_date: string
  end_date: string
  latest_mcp_at: number | null
  latest_mcp_archive_at: number | null
  latest_mcp_submission: (Submission & {trade_date:string; report_type:string}) | null
  future_missing: string[]
  rows: Slot[]
  serverchan_state: string
  report_sessions: MarketSession[]
  report_updates: boolean
  attempts_today: number
  daily_limit: number
  resets_at: number
}

export const publicationLabels = {
  archived:'已入库', waiting:'未到期', missing:'超期缺报', rejected:'已退回', test_only:'仅测试',
  closed:'休市', calendar_unknown:'日历未覆盖',
}
export const submitLabels = {
  created:'首次入库', updated:'修订入库', duplicate:'重复提交', rejected:'已退回',
  conflict:'版本冲突', error:'提交出错',
}
export const deliveryLabels: Record<string,string> = {
  disabled:'外发已关闭', no_key:'缺少凭据', unsubscribed:'未订阅时段',
  updates_disabled:'未订阅修订版', unknown:'无推送记录', expired:'已过期',
  pending:'等待发送', sending:'发送中', failed:'发送失败', accepted:'平台已受理',
}
export const rejectionHints: Record<string,string> = {
  database_unavailable:'数据库暂不可用，请检查系统健康状态。',
  calendar_missing:'请先补全该交易日的日历。', market_closed:'该日期休市，请核对报告日期。',
  validation_failed:'请检查报告结构、日期与来源声明。',
  base_version_mismatch:'请以当前最新版本为基础提交修订。',
  stale_generation:'报告生成时间早于或等于上次归档版本。',
  verified_section_downgrade:'修订不能降低已核实模块的核验等级。',
  partial_section_downgrade:'修订不能降低部分核实模块的核验等级。',
  test_migration_pending:'请先在测试归档中处理历史测试记录。',
}

export function hasGap(row: Slot) {
  return row.calendar === 'open' && row.overdue && row.version === null
}

export function groupDays(rows: Slot[], gapsOnly: boolean) {
  const groups = new Map<string,Slot[]>()
  for (const row of rows) {
    if (!groups.has(row.trade_date)) groups.set(row.trade_date, [])
    groups.get(row.trade_date)!.push(row)
  }
  // Keep all three cells on a day with gaps so that each column always means one session.
  return Array.from(groups, ([day, slots]) => ({ day, slots })).filter(d=>!gapsOnly || d.slots.some(hasGap))
}

export function slotDetail(row: Slot) {
  const submission = row.submission
  if (!row.version) return hasGap(row) && row.state !== 'missing' ? '超期缺报' : ''
  if (submission && ['rejected','conflict','error'].includes(submission.status)) return '最近提交已退回'
  if (row.delivery) return deliveryLabels[row.delivery.status] ?? '推送状态未知'
  return '无推送记录'
}

export function retryRequest(row: Slot) {
  const id = row.delivery?.id
  if (!row.delivery?.can_retry || !id || !row.version) return null
  return { id, trade_date:row.trade_date, report_type:row.report_type, version:row.version }
}
