import {everAutomatic} from './deliveryAudit.ts'
import type { ReportQuality } from './api'
import { sessions, type MarketSession } from './marketSessions.ts'

export type YearBoundary = { year:number; start_date:string; end_date:string; missing:string[] }

export type Submission = {
  automated_archive?: boolean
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
  retry_blocked?: string
  id?: number | null
}
export type DeliveryEvent = Omit<Delivery, 'can_retry'> & {version:number;decision:string}
export type PublicationPlans = Record<MarketSession,{enabled:boolean;start_date:string|null}>
export type Appointment = {id:number;run_at:number;status:'pending'|'running';attempts:number;retry_at:number|null}
export type GapKind = 'missing' | 'unconfirmed' | 'outside' | 'historical'
export type GapFilter = GapKind | 'planned' | ''
type ArchiveEvidence = { trade_date:string; version:number; at:number|null }
type Coverage = { total:number; usable:number; minimum:number; met:boolean; reason?:string|null }
export type ArchiveMetric = 'market_indices'|'sector_rankings'|'closes'
export type ArchiveCheck = {
  met:boolean; warnings:number; exclusions:number; empty:number
  evidence_missing?:number; inherited_rows?:number
  rows:Record<ArchiveMetric,Coverage>
  details?:ReportQuality['exclusions']
  zero_usable?:ArchiveMetric[]
  guidance?:Partial<Record<ArchiveMetric,string>>
}
export type PublicationDiagnostic = {
  mcp: (ArchiveEvidence & {first_day:string}) | null
  appointment_at: number | null
  running: boolean
  latest: (ArchiveEvidence & {quality:ArchiveCheck|null}) | null
}
export type Slot = {
  missing_alert?: boolean
  gap_kind?: GapKind | null
  trade_date: string
  report_type: MarketSession
  calendar: 'open' | 'closed' | 'unknown'
  state: 'archived' | 'waiting' | 'missing' | 'rejected' | 'test_only' | 'closed' | 'calendar_unknown' | 'outside_plan' | 'historical_gap'
  in_plan: boolean
  historical_gap: boolean
  migration_pending: boolean
  schedule: Appointment | null
  schedule_failed?: boolean
  delivery_history: DeliveryEvent[]
  overdue: boolean
  planned: string
  deadline: string
  monitor_enabled: boolean
  version: number | null
  archive_source?: Submission['source']|null
  archived_at: number | null
  last_test_at: number | null
  submission: Submission | null
  delivery: Delivery | null
}
export type PublicationData = {
  market_revision?:string
  diagnostics?: Record<MarketSession,PublicationDiagnostic> | null
  today: string
  now: number
  timezone: string
  start_date: string
  end_date: string
  latest_mcp_at: number | null
  latest_mcp_archive_at: number | null
  latest_mcp_submission: (Submission & {trade_date:string; report_type:string}) | null
  future_missing: string[]
  year_boundary?: YearBoundary | null
  worker_running?: boolean
  rows: Slot[]
  plans: PublicationPlans
  plans_revision: string
  settings_revision?: string
  monitor_sessions?: MarketSession[]
  serverchan_state: string
  monitor_enabled?: boolean
  alert_sessions?: MarketSession[]
  alert_channels?: ('serverchan'|'telegram')[]
  report_sessions: MarketSession[]
  report_updates: boolean
  attempts_today: number
  daily_limit: number
  resets_at: number
}

export const publicationLabels = {
  archived:'已入库', waiting:'未到期', missing:'超期缺报', rejected:'已退回', test_only:'仅测试',
  historical_gap:'历史空档', outside_plan:'计划外', closed:'休市', calendar_unknown:'日历未覆盖',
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
  backfill_requires_first_version:'请确认时段仍缺报，只能补录首份正式稿。',
  schedule_slot_busy:'预约尚未结束，暂不允许补录。',
  test_migration_pending:'请先在测试归档中处理历史测试记录。',
}

export function hasGap(row: Slot) {
  return row.calendar === 'open' && row.in_plan !== false && row.overdue && row.version === null
}

export function gapKind(row:Slot):GapKind|null {
  if (hasGap(row)) return row.gap_kind==='unconfirmed' ? 'unconfirmed' : 'missing'
  if (row.historical_gap && row.calendar==='open' && row.version===null)
    return row.gap_kind==='outside' ? 'outside' : 'historical'
  return null
}

export function gapBreakdown(rows:Slot[]) {
  const totals = {missing:0,unconfirmed:0,outside:0,historical:0}
  for (const row of rows) {
    const kind = gapKind(row)
    if (kind) totals[kind]++
  }
  return totals
}

const archiveLabels = {market_indices:'指数',sector_rankings:'板块',closes:'收盘价'}

// The list of report exclusions is not limited to prices. Keep every diagnostic
// in exactly one group, and distinguish missing samples from rejected ones.
export function archiveGroups(check:ArchiveCheck) {
  const details = check.details ?? []
  const metricOf = (section:string) => {
    if (section==='market_indices' || section==='sector_rankings') return section
    if (section==='stock_daily' || section==='portfolio_snapshot') return 'closes'
  }
  const groups = (Object.keys(archiveLabels) as ArchiveMetric[]).flatMap(key=>{
    const stat = check.rows[key]
    const items = details.filter(item=>metricOf(item.section)===key)
    const zero = check.zero_usable?.includes(key)
    const guidance = check.guidance?.[key]
    if (!items.length && !zero && !guidance && stat.met) return []
    const status = stat.reason==='not_applicable' ? '模块不适用' :
      zero ? '有记录但全部不可用' :
      !stat.total ? (stat.minimum ? '无样本' : '相关记录需核对') :
      stat.met ? '请核对排除项' : '未达目标'
    const label = key==='closes' && !stat.total && !stat.minimum ? '个股行情与持仓' : archiveLabels[key]
    return [{key,title:label+' · '+status,items,guidance}]
  })
  const other = details.filter(item=>!metricOf(item.section))
  return other.length ? [...groups,{key:'other',title:'其他模块',items:other,guidance:undefined}] : groups
}

export function archiveQuality(check:ArchiveCheck|null) {
  if (!check) return '无法复核，请检查归档格式'
  const labels = archiveLabels
  const metrics = (Object.keys(labels) as Array<keyof typeof labels>).flatMap(key=>{
    const metric = check.rows[key]
    if (!metric.minimum) return []
    return [labels[key]+' '+metric.usable+'/'+metric.total+(metric.met?'':' 未达标')]
  })
  if (check.warnings) metrics.push(check.warnings+' 项警告')
  if (check.exclusions) metrics.push(check.exclusions+' 组排除项')
  if (check.evidence_missing) metrics.push('行级证据缺 '+check.evidence_missing+' 项'+(check.inherited_rows?'（涉及 '+check.inherited_rows+' 行继承模块依据）':''))
  if (check.empty) metrics.push(check.empty+' 个适用模块为空')
  return [check.met?'模板门槛达标':'未达模板门槛',...metrics].join(' · ')
}

export function slotLabel(row:Slot) {
  if (row.state==='missing' && gapKind(row)==='unconfirmed') return '计划待核对'
  if (row.state==='historical_gap' && gapKind(row)==='outside') return '计划外空档'
  return publicationLabels[row.state]
}

export function repairDestination(row:Slot){
  if(row.migration_pending)return 'test'
  if(row.calendar==='unknown')return 'calendar'
  if(row.calendar==='closed')return 'closed'
  if(row.version)return 'revision'
  if(row.schedule)return 'scheduled'
  return 'backfill'
}
export function canBackfill(row:Slot) {
  return !row.version && row.calendar==='open' && (hasGap(row)||row.historical_gap) && !row.schedule && !row.migration_pending
}

export function failedBatches(row:Slot) {
  return row.delivery_history?.filter(item=>item.status==='failed').length ?? (row.delivery?.status==='failed'?1:0)
}

export function groupDays(rows: Slot[], filter: boolean | GapFilter) {
  const groups = new Map<string,Slot[]>()
  for (const row of rows) {
    if (!groups.has(row.trade_date)) groups.set(row.trade_date, [])
    groups.get(row.trade_date)!.push(row)
  }
  // Keep all three cells on a day with gaps so that each column always means one session.
  return Array.from(groups, ([day, slots]) => ({ day, slots })).filter(d=>
    !filter || d.slots.some(row=>filter===true || filter==='planned' ? hasGap(row) : gapKind(row)===filter))
}

export function slotDetail(row: Slot) {
  const submission = row.submission
  if (!row.version) {
    if (hasGap(row) && row.state !== 'missing') return gapKind(row)==='unconfirmed' ? '计划待核对' : '超期缺报'
    if (row.historical_gap && row.state !== 'historical_gap') return gapKind(row)==='outside' ? '计划外空档' : '历史空档'
    return ''
  }
  if (submission && ['rejected','conflict','error'].includes(submission.status)) return '最近提交已退回'
  if (row.delivery) return deliveryLabels[row.delivery.status] ?? '推送状态未知'
  return '无推送记录'
}

export function retryBlockReason(code: string) {
  const reasons: Record<string, string> = {
    worker_unavailable: '通知后台未运行，恢复后可补发。',
    disabled: '当前已关闭通知，请先启用通知通道。',
    unsubscribed: '当前未订阅该时段，请先恢复订阅。',
    updates_disabled: '当前未开启修订版推送，请先开启后再补发。',
    no_key: '当前 Server酱 SendKey 缺失或无效，请先检查通道配置。',
  }
  return reasons[code] ?? '当前无法补发，请刷新后核对配置。'
}

export function retryRequest(row: Slot) {
  const id = row.delivery?.id
  if (!row.delivery?.can_retry || row.delivery.retry_blocked || row.delivery.status !== 'failed' || !id || !row.version) return null
  return { id, trade_date:row.trade_date, report_type:row.report_type, version:row.version }
}

// Current configuration must never be used to infer a historical delivery decision.
export function subscriptionWarning(state:string, subscriptions:MarketSession[]) {
  if (state==='disabled') return '外发通知已关闭，报告归档后不会推送。'
  if (state==='not_configured' || state==='invalid') return '请先在消息通知中配置有效的 Server酱 凭据，再选择报告时段。'
  if (state!=='configured') return '暂时无法确认 Server酱 状态，请核对消息通知设置。'
  if (!subscriptions.length) return 'Server酱 已配置，但未订阅任何报告时段。告警和测试可以独立发送，日报不会自动推送。'
  return ''
}

export function gapSummary(rows:Slot[]) {
  const gaps = rows.filter(row=>gapKind(row)==='missing')
  const bySession = {pre_market:0, intraday:0, post_market:0}
  for (const row of gaps) bySession[row.report_type]++
  return {
    bySession,
    count:gaps.length,
    days:new Set(gaps.map(r=>r.trade_date)).size,
    migrationDays:[...new Set(rows.filter(r=>r.migration_pending).map(r=>r.trade_date))].sort(),
    outsidePlan:[...new Set(rows.filter(r=>r.monitor_enabled && r.historical_gap).map(r=>r.report_type))],
  }
}

// Current settings are independent of a historical report's delivery decision.
export function sessionSettings(data:PublicationData, session:MarketSession) {
  const row = data.rows.find(slot=>slot.report_type===session)
  const plan = data.plans[session]
  const planned = plan.enabled && (!plan.start_date || plan.start_date<=data.today)
  const scope = planScope(plan, data.plans_revision==='initial')
  const subscribed = data.report_sessions.includes(session)
  const report = !subscribed ? '未订阅'
    : data.serverchan_state!=='configured' ? '已订阅，通道不可用'
    : data.report_updates ? '已订阅，含修订' : '已订阅，仅首版'
  const check = data.monitor_enabled===false ? '监控已停用'
    : !row ? '状态未知' : !row.monitor_enabled ? '未启用' : '已启用 · '+row.deadline
  const channels = data.alert_channels?.map(c=>c==='serverchan'?'Server酱':'Telegram')
  const alert = !row?.monitor_enabled ? '检查未启用'
    : !data.alert_sessions || !channels ? '请核对消息通知设置'
    : !data.alert_sessions.includes(session) ? '仅站内记录'
    : channels.length ? channels.join('、') : '未配置可用通道'
  return {scope,report,check,alert,
    outside: !planned && !!row?.monitor_enabled,
    unsubscribed: planned && !subscribed}
}

// Plans refer to the Beijing trade date. Compare site wall times including
// day rollover and the offset for that date, independent of the browser zone.
export function sitePlan(day:string, planned:string, timeZone='Asia/Shanghai') {
  const instant = new Date(day+'T'+planned+':00+08:00')
  if (!Number.isFinite(instant.valueOf())) return ''
  try {
    const formatter = new Intl.DateTimeFormat('en-GB', {timeZone,year:'numeric',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
    const parts = Object.fromEntries(formatter.formatToParts(instant).map(p=>[p.type,p.value]))
    return parts.year.padStart(4,'0')+'-'+parts.month+'-'+parts.day+' '+parts.hour+':'+parts.minute
  } catch { return '' }
}

// All three sessions are checked against the current site date even when browsing history.
// An enabled plan is a local expectation, never evidence that an external job is running.
export function publicationFailures(rows:Slot[]) {
  const timeout=(row:Slot)=>row.delivery?.status==='expired' && row.delivery.last_error==='queue_expired'
  return {
    failed:rows.filter(row=>row.delivery?.status==='failed').length,
    expired:rows.filter(timeout).length,
    appointments:rows.filter(row=>!row.version && row.schedule_failed).length,
    rejected:rows.filter(row=>!row.version && row.state==='rejected' && !row.schedule_failed).length,
  }
}

export function publicationChecks(data:PublicationData) {
  return sessions.map(session=>{
    const id = session.id
    const settings = sessionSettings(data,id)
    const row = data.rows.find(slot=>slot.report_type===id)
    const plan = data.plans[id]
    const planned = plan.enabled && (!plan.start_date || plan.start_date<=data.today)
    const subscribed = data.report_sessions.includes(id)
    const localPlan = row && sitePlan(data.today,row.planned,data.timezone)
    const issues:string[] = []
    if (settings.outside) issues.push('计划外仍在检查缺报')
    if (!planned && subscribed) issues.push('计划外仍订阅报告')
    // Archive-only is a supported delivery mode. Keep subscription state visible.
    if (settings.unsubscribed && !row?.monitor_enabled) issues.push('计划内未订阅报告')
    if (subscribed && data.serverchan_state!=='configured') issues.push('Server酱 通道不可用')
    if (subscribed && data.serverchan_state==='configured' && data.attempts_today>=data.daily_limit)
      issues.push('今日 Server酱 请求额度已用完')
    if (planned && !row?.monitor_enabled) issues.push('未启用缺报检查')
    if (row?.monitor_enabled) {
      if (!localPlan) issues.push('请核对站点时区及计划投递时间')
      else if (data.today+' '+row.deadline<=localPlan) issues.push('缺报截止时间未晚于计划投递时间')
      if (!data.alert_sessions?.includes(id)) issues.push('缺报告警仅站内记录')
      else if (!data.alert_channels?.length) issues.push('缺报告警无可用通道')
    }
    if (data.worker_running===false && (subscribed || row?.monitor_enabled)) issues.push('后台服务未运行')
    const activity=data.diagnostics?.[id]
    const deliveryHint=row?.monitor_enabled && activity && !activity.mcp && !activity.running && !activity.appointment_at
      ? '已检查缺报，但没有 MCP 正式入库或待执行预约。若任务只在聊天中交付，请核对是否需要本站归档或调整缺报规则。'
      : ''
    if (deliveryHint) issues.push('外部任务交付方式待核对')
    return {...session,...settings,planned,issues,localPlan,deliveryHint}
  })
}

export function yearBoundaryWarning(range?:YearBoundary|null) {
  if (!range?.missing.length) return ''
  return '跨年日历提醒 · '+range.year+' 年 1 月尚缺 '+range.missing.length+' 天开休市记录，最早为 '+range.missing[0]+'。请按交易所日历核对，缺失日期不能判为休市。'
}

export function calendarWarning(missing:string[]) {
  if (!missing.length) return ''
  return '未来 14 天缺少 '+missing.length+' 天交易日历，最早为 '+missing[0]+'。请在投递前补全开市和休市日期。'
}

// Presets only prepare a draft. Preserve inactive start dates for manual reactivation.
export function planPreset(original: PublicationPlans, selected: readonly MarketSession[], start: string) {
  const proposal = {...original}
  for (const id of Object.keys(original) as MarketSession[]) {
    const enabled = selected.includes(id)
    proposal[id] = { enabled, start_date: enabled ? start || null : original[id].start_date }
  }
  return proposal
}

export function planPreview(rows: Slot[], draft: PublicationPlans) {
  let previous = 0, planned = 0, historical = 0
  for (const row of rows) {
    // The server classifies an overdue unarchived slot as one of these two
    // states; neither the user's local clock nor a future trade day is relevant.
    if (row.calendar !== 'open' || row.version !== null || !(row.overdue || row.historical_gap)) continue
    if (hasGap(row)) previous++
    const rule = draft[row.report_type]
    if (rule.enabled && (!rule.start_date || rule.start_date <= row.trade_date)) planned++
    else historical++
  }
  return {previous, planned, historical}
}

export function planScope(plan:PublicationPlans[MarketSession],inferred:boolean) {
  if (inferred) return '按入库与当日记录推断'
  return !plan.enabled ? '未纳入' : plan.start_date ? plan.start_date+' 起' : '全部日期'
}

export function plansDiffer(current:PublicationPlans, draft:PublicationPlans) {
  return sessions.some(({id})=>current[id].enabled!==draft[id].enabled ||
    (current[id].start_date||null)!==(draft[id].start_date||null))
}

// Explicit choices resolve unconfirmed slots. A settings-only edit leaves them intact.
export function planChanges(rows:Slot[], draft:PublicationPlans, writePlans=true) {
  const previous = gapBreakdown(rows)
  if (!writePlans) return {previous:previous.missing, unconfirmed:previous.unconfirmed, planned:previous.missing,
    outside:previous.outside, historical:previous.historical}
  const next = planPreview(rows, draft)
  const outside = rows.filter(row=>gapKind(row) && !draft[row.report_type].enabled).length
  return {previous:previous.missing, unconfirmed:previous.unconfirmed, planned:next.planned,
    outside, historical:next.historical-outside}
}

export type ReportDiagnostic = {
  trade_date: string; version: number; status: string; attempts: number | null; last_error: string | null; superseded_count?:number
}

export function deliveryAdvice(status:string) {
  switch (status) {
    case 'accepted': return '请在微信或 App 核对收件。若未收到，请检查平台推送日志及接收通道。'
    case 'expired': return '此批次已停止发送，请核对通知记录中的过期原因。'
    case 'failed': return '请先排除错误，再到自动发布中心核对该版本能否补发。'
    case 'sending': return '正在请求平台，请勿重复发送。'
    case 'pending': return '请检查今日剩余额度与通知记录中的重试时间。'
    case 'disabled': return '归档时外发已关闭。'
    case 'no_key': return '归档时缺少 Server酱 凭据。'
    case 'unsubscribed': return '归档时未订阅该时段。'
    case 'updates_disabled': return '归档时未订阅修订通知。'
    default: return '没有完整的历史推送记录，无法判断当时是否发送。'
  }
}

export type PublicationDraft = {
  revision:string
  settings_revision:string
  plans:PublicationPlans
  monitor_sessions:MarketSession[]
  alert_sessions:MarketSession[]
  report_sessions:MarketSession[]
}

export function wizardDraft(data:PublicationData):PublicationDraft {
  return {
    revision:data.plans_revision,
    settings_revision:data.settings_revision ?? '',
    plans:JSON.parse(JSON.stringify(data.plans)),
    monitor_sessions:[...(data.monitor_sessions ?? [])],
    alert_sessions:[...(data.alert_sessions ?? [])],
    report_sessions:[...data.report_sessions],
  }
}

// Keep choices independent. A preset must never enable a global switch or
// subscribe an unavailable channel, even when an old subscription is dormant.
export function linkPlans(draft:PublicationDraft, data:PublicationData):PublicationDraft {
  const selected = sessions.filter(s=>draft.plans[s.id].enabled).map(s=>s.id)
  return {...draft,
    monitor_sessions:data.monitor_enabled ? selected : draft.monitor_sessions,
    alert_sessions:data.alert_channels?.length ? [...selected] : draft.alert_sessions,
    report_sessions:data.serverchan_state==='configured' ? [...selected] : draft.report_sessions,
  }
}

export function wizardChecks(draft:PublicationDraft, data:PublicationData, writePlans=plansDiffer(data.plans,draft.plans)) {
  const rows = data.rows.map(r=>({...r,
    monitor_enabled:!!data.monitor_enabled && draft.monitor_sessions.includes(r.report_type)}))
  return publicationChecks({...data,...draft,rows,plans_revision:writePlans?'draft':data.plans_revision})
}

export type Mode = 'chat'|'archive'|'notify'|'custom'
export function deliveryMode(draft:PublicationDraft,id:MarketSession):Mode {
  const enabled=draft.plans[id].enabled
  const monitored=draft.monitor_sessions.includes(id)
  const subscribed=draft.report_sessions.includes(id)
  if (!enabled && !monitored && !subscribed && !draft.alert_sessions.includes(id)) return 'chat'
  if (!enabled || !monitored) return 'custom'
  return subscribed?'notify':'archive'
}

// A mode edits only one session in the local draft. No background writes.
export function setDelivery(draft:PublicationDraft,id:MarketSession,mode:string,start:string,configured:boolean) {
  if (!['chat','archive','notify'].includes(mode) || (mode==='notify'&&!configured))return
  const rule=draft.plans[id]
  if(mode!=='chat' && !rule.enabled)rule.start_date=start||null
  rule.enabled=mode!=='chat'
  for(const k of ['monitor_sessions','report_sessions','alert_sessions'] as const) {
    if(k==='alert_sessions' && mode!=='chat') continue
    draft[k]=draft[k].filter(s=>s!==id)
    if(k==='monitor_sessions'?rule.enabled:k==='report_sessions'&&mode==='notify')draft[k].push(id)
  }
}

export function automaticTrend(rows:Slot[]) {
  const days=new Map<string,{total:number;success:number;manual:number}>()
  for(const slot of rows) {
    if(slot.calendar!=='open'||!slot.in_plan||gapKind(slot)==='unconfirmed'||(!slot.version&&!slot.overdue))continue
    const day=days.get(slot.trade_date)??{total:0,success:0,manual:0}
    day.total++
    if(slot.version){
      if(everAutomatic(slot))day.success++
      else day.manual++
    }
    days.set(slot.trade_date,day)
  }
  return [...days.entries()].sort(([a],[b])=>a.localeCompare(b))
}

export function deliveryPath(data:PublicationData,id:MarketSession){
  const plan=data.plans[id],active=plan.enabled&&(!plan.start_date||plan.start_date<=data.today)
  const row=data.rows.find(r=>r.report_type===id)
  const check=!!row?.monitor_enabled&&data.monitor_enabled!==false
  const receipt=data.report_sessions.includes(id)
  const evidence=data.diagnostics?.[id]
  const source=!evidence?'待查询':evidence.mcp?'最近 MCP 归档 '+evidence.mcp.trade_date:
    evidence.running||evidence.appointment_at?'存在站内预约':'暂无 MCP 归档或预约'
  const next=!active&&(check||receipt)?'核对计划外的监控或订阅':
    !active?'未进入计划':!row?'请刷新时段状态':
    data.worker_running===false?'检查后台服务':
    !check?'核对缺报规则':
    evidence&&!evidence.mcp&&!evidence.running&&!evidence.appointment_at?'核对外部任务是否向本站投递':
    !receipt?'仅归档，如需微信日报请订阅':
    data.serverchan_state!=='configured'?'检查 Server酱 通道':
    data.attempts_today>=data.daily_limit?'已达今日推送上限':'核对最新报告回执'
  const configured=data.plans_revision!=='initial'
  const task=evidence?.running?'站内任务执行中':evidence?.appointment_at?'已有站内预约':
    evidence?.mcp?'有 MCP 入库记录':!evidence?'任务状态待查':'未见站内预约或 MCP 入库'
  const mode=!active?(check||receipt?'计划外仍检查或订阅':plan.enabled?'尚未开始':
    configured?'仅聊天或不归档':'未明确配置'):!configured&&!evidence?.mcp&&!evidence?.running&&!evidence?.appointment_at?
    '待确认交付方式':receipt?'归档并订阅微信':'仅归档'
  const archived=data.rows.filter(r=>r.report_type===id&&r.version).sort((a,b)=>b.trade_date.localeCompare(a.trade_date))[0]
  const last=archived?archived.trade_date+' V'+archived.version+' · '+(deliveryLabels[archived.delivery?.status??'unknown']??'待核对'):'所选期间暂无正式归档'
  return {source,next,active,receipt,check,mode,task,last}
}
