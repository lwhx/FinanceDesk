import {sessionTitle} from './marketSessions'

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
  notify_revision?:string;future_missing?:string[];
  report_sessions?:string[];report_updates?:boolean;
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
export function stamp(value:number|null,tz='Asia/Shanghai'){return value===null?'—':new Date(value*1000).toLocaleString('zh-CN',{timeZone:tz||'Asia/Shanghai',hour12:false})}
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
