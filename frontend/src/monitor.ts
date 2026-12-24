export interface Incident {
  id:number;incident_key:string;kind:string;subject:string;message:string;state:string;
  first_seen:number;last_seen:number;finished_at:number|null
}
export interface Notice {
  id:number;channel:string;kind:string;status:string;created_at:number;attempts:number;
  next_attempt:number;last_error:string|null;finished_at:number|null
}
export interface Channel {state:string;attempts_today:number;daily_limit:number}
export interface MonitorStatus {
  enabled:boolean;notify_enabled:boolean;config_error:string|null;report_deadline:string;timezone:string;
  disk_used_threshold_pct:number;min_free_mib:number;last_check:number|null;last_error:string|null;
  disk:{total_bytes:number;free_bytes:number;used_pct:number|null}|null;database:string;
  latest_by_session:Record<string,string|null>; latest_report_date:string|null;active_count:number;incidents:Incident[];notifications:Notice[];
  channels:Record<string,Channel>
}
export const channelLabels:Record<string,string>={serverchan:'Server酱（Turbo / ³）',telegram:'Telegram'}
export const stateLabels:Record<string,string>={active:'未恢复',resolved:'已恢复',expired:'已过期/不适用',
  pending:'等待发送/重试',sending:'发送中',accepted:'平台已受理',failed:'发送失败',
  configured:'已配置',not_configured:'未配置',invalid:'配置异常',disabled:'未启用'}
export const errors:Record<string,string>={
 invalid_pre_market_deadline:'请使用 HH:MM 格式填写盘前截止时间。',
 invalid_intraday_deadline:'请使用 HH:MM 格式填写盘中截止时间。',
 invalid_report_deadline:'请使用 HH:MM 格式填写盘后截止时间。',
 notification_not_configured:'通道未配置或监控未运行。',
 notification_daily_limit:'已达到本通道今日请求上限。',notification_test_busy:'已有测试待处理，或距离上次测试不足五分钟。',
 unknown_notification_channel:'未知通道。',provider_rejected:'平台拒绝请求，请检查账号、通道和额度。',
 provider_transport_error:'网络连接或响应异常。',provider_invalid_response:'平台响应格式异常。',
 interrupted:'进程中断，发送结果未知。',queue_expired:'队列超过24小时，已停止发送。',incidents_cleared:'告警已恢复或停用，已取消重试。',settings_changed:'配置变更，旧消息已过期。'}
export function errorLabel(code:string){return errors[code]||code}
export function stamp(value:number|null,tz='Asia/Shanghai'){return value===null?'—':new Date(value*1000).toLocaleString('zh-CN',{timeZone:tz||'Asia/Shanghai',hour12:false})}
export function bytes(value:number|undefined){if(value===undefined)return '—';return value>=1073741824?(value/1073741824).toFixed(2)+' GiB':(value/1048576).toFixed(1)+' MiB'}
