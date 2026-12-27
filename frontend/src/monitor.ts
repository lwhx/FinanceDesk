import {deliveryLabels,type YearBoundary } from './publications.ts'
import {sessionTitle} from './marketSessions.ts'
import { stamp } from './time.ts'
export { stamp }

export interface Incident {
  id:number;incident_key:string;kind:string;subject:string;message:string;state:string;
  first_seen:number;last_seen:number;finished_at:number|null
}
export interface Notice {
  id:number;channel:string;kind:string;status:string;created_at:number;attempts:number;
  trade_date?:string;report_type?:string;version?:number
  next_attempt:number;eligible_at?:number;expires_at?:number;last_error:string|null;finished_at:number|null
}
export interface Channel {resets_at?:number;state:string;attempts_today:number;daily_limit:number;test_pending:boolean;test_available_at:number|null}
export interface MonitorStatus {
  notify_revision?:string;future_missing?:string[];year_boundary?:YearBoundary|null;active_by_kind?:Record<string,number>;
  report_sessions?:string[];report_updates?:boolean
  report_diagnostics?:Record<string,{trade_date:string;version:number;status:string}|null>
  enabled:boolean;notify_enabled:boolean;worker_running:boolean;config_error:string|null;report_deadline:string;timezone:string;
  disk_used_threshold_pct:number;min_free_mib:number;last_check:number|null;last_error:string|null;
  disk:{total_bytes:number;free_bytes:number;used_pct:number|null}|null;database:string;
  latest_by_session:Record<string,string|null>; latest_report_date:string|null;active_count:number;incidents:Incident[];notifications:Notice[];
  rules:Record<string,boolean>;channels:Record<string,Channel>
}
export const channelLabels:Record<string,string>={serverchan:'Server酱（Turbo / ³ / Max）',telegram:'Telegram'}
export const stateLabels:Record<string,string>={active:'未恢复',resolved:'已恢复',expired:'已过期/不适用',
  pending:'等待发送/重试',sending:'发送中',accepted:'平台已受理',failed:'发送失败',
  configured:'已配置',not_configured:'未配置',invalid:'配置异常',disabled:'未启用'}
export const errors:Record<string,string>={
 invalid_pre_market_deadline:'请使用 HH:MM 格式填写盘前截止时间。',
 invalid_intraday_deadline:'请使用 HH:MM 格式填写盘中截止时间。',
 invalid_report_deadline:'请使用 HH:MM 格式填写盘后截止时间。',
 notifications_disabled:'请先开启外发通知并保存。',notification_not_configured:'请先配置并保存通道凭据。',
 notification_worker_unavailable:'通知服务未运行，请检查服务状态。',report_unavailable:'对应的正式报告版本不可用。',
 provider_response_too_large:'平台响应过大，无法确认发送结果。',restored_queue:'备份恢复后不重发历史消息。',
 report_superseded:'平台已受理同日同时段的新版，旧版已停止重试。',
 notification_internal_error:'通知处理失败，请检查应用运行状态。',
 provider_http_400:'平台拒绝消息格式，请检查标题和正文。',provider_http_401:'凭据无效或已被撤销。',
 provider_http_403:'平台拒绝访问，请检查账号、密钥状态及 IP 限制。',
 provider_http_429:'平台限制请求频率或额度，请检查通道用量。',
 notification_daily_limit:'已达到本通道今日请求上限。',notification_test_busy:'已有测试待处理，或距离上次测试不足五分钟。',
 unknown_notification_channel:'未知通道。',provider_rejected:'平台拒绝请求，请检查账号、通道和额度。',
 provider_transport_error:'网络连接或响应异常。',provider_invalid_response:'平台响应格式异常。',
 interrupted:'进程中断，发送结果未知。',queue_expired:'队列超过24小时，已停止发送。',incidents_cleared:'告警已恢复或停用，已取消重试。',settings_changed:'配置变更，旧消息已过期。'}
export function errorLabel(code:string) {
  if (errors[code]) return errors[code]
  const rejection = /^provider_rejected_(key|quota|rate|channel|other)_(-?\d+|unknown)$/.exec(code)
  if (rejection) {
    const reasons:Record<string,string> = {
      key:'请检查 SendKey 是否有效', quota:'请检查平台剩余额度', rate:'请求过于频繁，请稍后再试',
      channel:'请检查接收通道绑定', other:'请在 Server酱 控制台核对推送日志'
    }
    return '平台拒绝请求（'+rejection[2]+'），'+reasons[rejection[1]]+'。'
  }
  if (/^provider_http_\d{3}$/.test(code)) return '平台返回 HTTP '+code.slice(-3)+'，请检查推送服务。'
  return code
}

export function noticeType(row:Notice) {
  if (row.kind==='test') return '手动测试'
  if (row.kind!=='report') return '异常摘要'
  if (!row.report_type || !row.trade_date || !row.version) return '报告发布'
  return row.trade_date+' '+sessionTitle(row.report_type)+' V'+row.version
}

export function testBlock(data:MonitorStatus|null, key:string) {
  if(!data) return '正在读取通道状态'
  if(!data.notify_enabled) return '外发通知已关闭'
  if(!data.worker_running) return '通知服务未运行'
  const channel=data.channels[key]
  if(!channel || channel.state!=='configured') return '请先保存有效的通道凭据'
  if(channel.attempts_today>=channel.daily_limit) return '已达到今天的本地上限'
  if(channel.test_pending) return '已有测试等待发送或重试'
  if(channel.test_available_at) return stamp(channel.test_available_at,data.timezone)+' 后可再次测试'
  return ''
}
export function bytes(value:number|undefined){if(value===undefined)return '—';return value>=1073741824?(value/1073741824).toFixed(2)+' GiB':(value/1048576).toFixed(1)+' MiB'}

export function pendingLabel(r:Notice, data:MonitorStatus) {
  const channel=data.channels[r.channel]
  const when=r.eligible_at??r.next_attempt
  if(r.expires_at && when>=r.expires_at)
    return '有效期内没有可用的重试窗口，将于 '+stamp(r.expires_at,data.timezone)+' 到期'
  const capped=channel && channel.attempts_today>=channel.daily_limit
  return (capped?'本地额度已用完，':'')+'不早于 '+stamp(when,data.timezone)
}

export function reportReadiness(data:MonitorStatus) {
  const c=data.channels.serverchan
  if (!data.notify_enabled) return '外发通知已关闭'
  if (!c || c.state!=='configured') return '缺少有效的 Server酱 凭据'
  if (!data.report_sessions?.length) return '未订阅报告时段，告警和测试不代表收到日报'
  if (!data.worker_running) return '后台通知服务未运行'
  if (c.attempts_today>=c.daily_limit)
    return '本地请求额度已用完'+(c.resets_at?'，重置时间 '+stamp(c.resets_at,data.timezone):'')
  return '已满足报告推送的本地配置条件'
}

// The history table is capped at 100 rows. Counts use the server's full snapshot.
export function activeIncidentGroups(data:Pick<MonitorStatus,'active_by_kind'|'incidents'>) {
  const counts:Record<string,number> = {...data.active_by_kind}
  if (!data.active_by_kind) {
    for (const row of data.incidents) {
      if (row.state==='active') counts[row.kind]=(counts[row.kind]??0)+1
    }
  }
  const groups = [
    {title:'缺报与投递',action:'publications',kinds:['pre_market_missing','intraday_missing','report_missing','mcp_publish'],hint:'核对投递记录、截止时间和正式归档，再决定是否补录。'},
    {title:'交易日历',action:'calendar',kinds:['calendar_missing'],hint:'核对并补全对应日期的开休市记录。'},
    {title:'OAuth 授权',action:'',kinds:['credential_deadline','oauth_refresh','oauth_expiring','oauth_expired'],hint:'在系统管理中核对授权有效期与最近刷新结果。'},
    {title:'WebDAV 备份',action:'',kinds:['backup_drill','backup_config','backup_failed','backup_overdue','backup_retention'],hint:'核对最近备份记录、存储空间与保留策略。'},
    {title:'存储空间',action:'',kinds:['disk_space','disk_probe'],hint:'检查数据库所在磁盘的可用容量与访问权限。'},
  ]
  const known = new Set(groups.flatMap(group=>group.kinds))
  groups.push({title:'其他异常',action:'',kinds:Object.keys(counts).filter(key=>!known.has(key)),hint:'请查看异常记录。'})
  return groups.map(group=>({...group,count:group.kinds.reduce((n,k)=>n+(counts[k]??0),0)}))
    .filter(group=>group.count>0)
}

export function reportRoute(data:MonitorStatus,session:string){
  const subscribed=!!data.report_sessions?.includes(session)
  const channel=data.channels.serverchan
  const archive=data.latest_by_session[session]
  const latest=data.report_diagnostics?.[session]
  const receipt=data.notifications.find(n=>n.channel==='serverchan'&&n.kind==='report'&&n.report_type===session&&
    n.trade_date===archive&&(!latest||n.version===latest.version))
  const status=latest?.trade_date===archive?latest.status:receipt?.status
  const step=!subscribed?'未订阅，按需勾选并保存':!data.notify_enabled?'请开启外发通知':
    channel?.state!=='configured'?'检查 SendKey':!data.worker_running?'检查后台服务':
    channel.attempts_today>=channel.daily_limit?'今日请求额度已用完':!archive?'等待首次正式归档':
    !status||status==='unknown'?'近期无最新归档的回执，请查发布中心':
    status==='accepted'?'平台已受理，请核对微信收件':
    status==='failed'?'请查失败原因和重试条件':deliveryLabels[status]||stateLabels[status]||'请核对回执'
  return {subscribed,step,receipt}
}

// A current subscription is not evidence about a historical delivery.
// Count a version only once even when manual retries created several batches.
export function reportHistory(data:MonitorStatus,session:string){
  const current=data.report_diagnostics?.[session]
  const notices=data.notifications.filter(n=>n.channel==='serverchan'&&n.kind==='report'&&n.report_type===session&&
    n.trade_date&&n.version)
  const accepted=new Set(notices.filter(n=>n.status==='accepted').map(n=>n.trade_date+'/'+n.version))
  const older=notices.find(n=>!current||n.trade_date!==current.trade_date||n.version!==current.version)
  return {accepted:accepted.size,older}
}
