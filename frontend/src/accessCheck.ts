import {compareGrant,scopeDiff,type McpTool} from './mcpScopes.ts'
export type ToolEvent={server?:string;time:number;tool:string;ok:boolean;scopes:string[];count:number;expected?:number;unexpected?:number;missing_tools?:string[];preview:boolean;strict?:boolean;thresholds?:boolean;missing?:string[]}
export type Usage={handshake?:{time:number;server:string;version:string|null;protocol:string|null};call?:ToolEvent;discovery?:ToolEvent;publication?:ToolEvent;preflight?:ToolEvent}
export type Access={ref:string;refresh_expires:number|null;scopes?:string[];usage?:Usage;last_access_scopes?:string[]|null;last_access_expires?:number|null}
export function aligned(scopes:string[]|undefined|null,goal:string[]){
  if(!scopes?.length||!goal.some(s=>s!=='offline_access'))return false
  const d=scopeDiff(scopes,goal)
  return !d.added.length&&!d.removed.length
}
export function recheckAccess(grants:Access[],before:string[],goal:string[],now:number){
  const fresh=grants.filter(g=>!before.includes(g.ref)&&Number(g.refresh_expires)>now)
  if(!fresh.length)return '等待 ChatGPT 完成新授权'
  const matching=fresh.filter(g=>aligned(g.scopes,goal))
  if(!matching.length)return '已发现新授权，但权限与已保存的目标不同，请核对同意页'
  const used=matching.find(g=>aligned(g.last_access_scopes,goal)&&Number(g.last_access_expires)>now&&
    [g.usage?.call,g.usage?.discovery].some(e=>e?.ok&&aligned(e.scopes,goal)))
  return used?'已核实新授权 '+used.ref.slice(0,8)+' 的权限与工具访问':'新授权权限相符，等待同一授权以目标权限刷新工具或成功调用'
}
export function deadline(seconds:number){
  if(seconds<=0)return '已到期'
  for(const days of [1,7,30])if(seconds<=days*86400)return days+' 天内到期'
  return ''
}

export function accessReview(g:Access,goal:string[],tools:McpTool[],now:number){
  const required=compareGrant(tools,goal)?.matched.length
  const granted=compareGrant(tools,g.scopes)?.matched.length
  const seen=g.usage?.discovery
  const exists=Number(g.refresh_expires)>now
  const active=Number(g.last_access_expires)>now&&aligned(g.last_access_scopes,goal)
  const matches=aligned(g.scopes,goal)
  const ready=!!(exists&&matches&&active&&required&&seen?.ok&&!seen.unexpected&&!seen.missing_tools?.length&&seen.count===required&&
    aligned(seen.scopes,goal)&&granted===required)
  const reason=!exists?'刷新授权已失效':!matches?'授权与目标不一致':!required?'工具目录待核对':
    !active?'等待以目标权限访问':!seen?'请刷新客户端工具目录':!ready?'最近返回的工具清单与目标不符':'已核对目标权限及实际返回目录'
  return {required,granted,seen:seen?.count,ready,reason}
}
export function protocolHint(usage?:Usage) {
  const item=usage?.publication
  if(!item?.missing)return '尚无可核对的投递协议记录'
  if(item.missing.length)return '疑似旧版协议，最近请求缺少或不符合 '+item.missing.join('、')+'。请对比客户端定义，勿降级试投'
  if(!item.ok)return '请求参数齐全，执行失败，请核对回执'
  if(!item.strict)return '参数齐全，最近请求未开启严格模式'
  if(item.thresholds===false)return '严格请求未达到正式保护要求，请检查各时段阈值'
  return item.preview?'最近严格预检成功':'最近严格提交成功，预检须另行核对'
}

export function jointReview(g:Access,goal:string[],tools:McpTool[],now:number){
  const review=accessReview(g,goal,tools,now)
  const check=g.usage?.preflight
  const needsPreview=goal.includes('reports.write')
  const verified=check?.tool==='publish_daily_report'&&check.preview&&check.ok&&check.strict&&
    check.thresholds===true&&check.missing?.length===0&&aligned(check.scopes,goal)&&check.time>=(g.usage?.discovery?.time??Infinity)
  const last=g.usage?.publication
  const regression=!!(needsPreview&&last&&!last.preview&&check&&last.time>=check.time&&
    (!last.strict||last.missing?.length!==0||last.thresholds!==true))
  const complete=review.ready&&!regression&&(!needsPreview||!!verified)
  const detail=regression?'预检后的提交协议不完整，请更新客户端后重新预检':
    !review.ready?review.reason+'，请完成授权与目录核对':!needsPreview?'无投递权限，跳过协议预检':
    verified?'目录与严格预检均已通过':'请在同一授权刷新目录后，显式填写全部参数并按保护阈值通过严格预检'
  return {...review,complete,detail}
}
