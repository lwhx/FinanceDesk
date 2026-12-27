import {capability,centerChannel,everAutomatic,expectation} from './deliveryAudit.ts'
import {sessions} from './marketSessions.ts'
import {stamp} from './time.ts'
import {jointReview,type Access} from './accessCheck.ts'
import type {McpTool} from './mcpScopes.ts'
import {sessionTitle,type MarketSession} from './marketSessions.ts'
import type {PublicationData} from './publications.ts'
export type DrillPolicy={mode:'local'|'webdav'|'both';interval:number;at:string|null}
export type BackupState={
  checked_at?:string
  local_schedule?:{due:boolean;next_at:string|null;retry:boolean;claimed:boolean}
  policy?:DrillPolicy;local_history?:{automatic?:boolean;at:string;verified:boolean;snapshot?:string;versions?:number;code?:string;revision?:string}[];local:null|{blocked?:'snapshot_in_use';snapshot?:string;count:number;latest:number|null};configured:boolean;scheduled:boolean;verified:boolean;last_run:string|null;restored:string|null;due:boolean;failed:boolean}
export type Activity={server_time:number;grants:Access[]}
export type Connection={scope:string;active:boolean;configured:boolean}
export function backupStatus(b?:BackupState){
  const local=!b?.local?'本地目录不可读或未挂载':b.local.count?'本地候选 '+b.local.count+' 份 · 最近 '+stamp(b.local.latest):'未发现本地快照'
  const remote=!b?'WebDAV 状态未知':!b.configured?'WebDAV 未配置':b.last_run==='failed'?'最近备份失败':
    b.verified?'当前目标已验证':'当前目标待备份'
  const restore=!b?'校验状态未知':b.failed?'最近恢复校验失败':!b.restored?'未通过恢复校验':b.due?'需重新校验':'近 30 天恢复校验通过'
  const latest=b?.local_history?.[0]
  const plan=b?.policy?.interval?b.local_schedule:undefined
  const same=!!(!b?.local?.blocked&&latest?.snapshot&&b?.local?.count&&latest.snapshot===b.local.snapshot)
  const now=Date.parse(b?.checked_at??'')
  const old=!!b?.local?.latest&&now-b.local.latest*1000>=30*86400000
  const stale=latest?.verified&&!b?.policy?.interval&&now-Date.parse(latest.at)>=30*86400000
  const timing=!plan?'':plan.claimed?'本轮演练已领取，稍后刷新核对结果':
    plan.due?(plan.retry?'失败重试已到期':'自动演练已到期')+'，待后台检查':
    (plan.retry?'下次失败重试':'下次自动演练')+' · '+stamp(plan.next_at)+'（北京时间）'
  const status=!b?'本地演练状态未知':b.local?.blocked?'最新快照存在 SQLite 日志或共享文件，暂不可验收。请重新生成独立备份后核对':!latest?'暂无本地演练记录':!latest.verified?'最近本地演练失败':
    !same?'快照已变化或不可读，请重新演练':plan?.due?'当前快照上轮通过，已到复验期':'当前快照演练通过'
  const drill=[status,old&&'最新快照已满 30 天，建议更新备份',stale&&'演练已满 30 天，建议复验',timing].filter(Boolean).join(' · ')
  const offsite='异机恢复未在本站验证'
  const mode=b?.policy?.mode??'webdav'
  const remoteOK=!!(b?.configured&&b.verified&&b.last_run!=='failed'&&b.restored&&!b.failed&&!b.due)
  const localOK=!!(latest?.verified&&same&&!plan?.due)
  const label={webdav:'WebDAV',local:'当前本地快照',both:'本地与 WebDAV'}[mode]
  return {local,drill,remote,restore,offsite,label,ok:mode==='both'?remoteOK&&localOK:mode==='local'?localOK:remoteOK}
}
export function clientStatus(config:Connection|undefined,data:Activity|undefined,tools:McpTool[]){
  if(!config||!data||!Array.isArray(data.grants)||!tools.length)return {ok:false,note:'授权或工具目录读取失败'}
  if(!config.active)return {ok:false,note:config.configured?'OAuth 已暂停':'OAuth 未配置'}
  const reviews=data.grants.map(g=>jointReview(g,config.scope.split(' '),tools,data.server_time))
  if(!reviews.length)return {ok:false,note:'尚无实际连接'}
  const count=reviews.filter(r=>r.ready).length
  const complete=reviews.filter(r=>r.complete).length
  const first=reviews.find(r=>!r.ready)??reviews.find(r=>!r.complete)??reviews[0]
  return {ok:count===reviews.length,joint:complete===reviews.length,note:complete+' 个连接联合验收通过 · '+count+' / '+reviews.length+' 个连接目录符合目标 · '+first.detail+
    ' · 授权 '+(first.granted??'—')+' / 目标 '+(first.required??'—')+' 个工具'}
}
export function deliveryStatus(center?:PublicationData){
  if(!Array.isArray(center?.rows)||!Array.isArray(center?.report_sessions))return {ok:false,note:'发布记录未知'}
  const channel=centerChannel(center)
  const problems:string[]=[]
  const current:string[]=[]
  for(const {id,title} of sessions){
    const rows=center.rows.filter(r=>r.report_type===id)
    const monitored=rows.some(r=>r.monitor_enabled)
    const planned=center.plans?.[id]?expectation(center,id).required:monitored
    const route=capability(channel,id)
    const activity=center.diagnostics?.[id]
    const completed=rows.some(r=>r.in_plan!==false&&everAutomatic(r))
    const scheduled=rows.some(r=>r.schedule)
    if(monitored&&!planned)problems.push(title+' 监控与计划待核对')
    if((monitored||planned)&&!completed&&!scheduled&&!activity?.running&&!activity?.appointment_at)
      problems.push(title+' 本期未见 MCP 归档或预约')
    if(planned&&!monitored)problems.push(title+' 未监控')
    if(route.subscribed&&!planned)problems.push(title+' 订阅与归档计划待核对')
    if(route.subscribed&&!route.ready)problems.push(title+' '+route.label)
    if(planned&&completed)current.push(title)
  }
  const subs=center.report_sessions.map(sessionTitle)
  const remaining=capability(channel,'post_market').left
  const cap=remaining===null?'额度待核对':'今日共享请求剩余 '+remaining+' 次'
  return {ok:!!center.diagnostics&&!problems.length&&!!subs.length&&!!current.length,
    note:[...problems,current.length?'本期有自动入库 '+current.join('、'):'',
      subs.length?'订阅 '+subs.join('、'):'未订阅微信日报',cap,'请另核对平台受理与手机收件'].filter(Boolean).join(' · ')}
}
export function pushAdvice(session:MarketSession,form:{enabled:boolean;report_updates:boolean;report_sessions:string[];daily_limit:number},
  configured:boolean,version:number,attempts?:number,running?:boolean){
  if(!form.enabled)return '外发关闭，预计不发送'
  if(!form.report_sessions.includes(session))return '未订阅，若需收件请勾选'+sessionTitle(session)
  if(!configured)return '缺少通道凭据，请先配置'
  if(version>1&&!form.report_updates)return '仅订阅首版，修订版不会发送'
  if(running===false)return '后台服务未运行'
  if(attempts!==undefined&&attempts>=form.daily_limit)return '今日额度已用完，需等待重置'
  return '新归档满足表单条件时，首次发送预计占用 1 次请求，重试另计'
}
