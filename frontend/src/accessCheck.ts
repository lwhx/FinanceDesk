import {mcpScopeOptions,compareGrant,scopeDiff,type McpTool} from './mcpScopes.ts'
export type ToolEvent={receipt?:'failed'|'preview'|'test'|'created'|'updated'|'duplicate'|'unknown';server?:string;time:number;tool:string;ok:boolean;scopes:string[];count:number;expected?:number;unexpected?:number;missing_tools?:string[];preview:boolean;strict?:boolean;thresholds?:boolean;missing?:string[]}
export type ProtocolWarning={first:number;time:number;count:number;missing:string[];server?:string}
export type Usage={protocol_warning?:ProtocolWarning|null;handshake?:{time:number;server:string;version:string|null;protocol:string|null};call?:ToolEvent;discovery?:ToolEvent;publication?:ToolEvent;preflight?:ToolEvent}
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
  return {required,granted,seen:seen?.count,authorized:exists&&matches,ready,reason}
}
// Never combine scopes from different grants. A past access tells us what
// the client asked for then, independently of whether that token is still live.
export function permissionRows(g:Access,goal:string[]){
  return mcpScopeOptions.map(([code,label])=>{
    const target=goal.includes(code)
    const granted=g.scopes?.includes(code)
    const used=g.last_access_scopes?.includes(code)
    const action=granted==null?'授权待确认':target&&!granted?'需重新授权':
      granted&&!target?'旧授权另有，核对是否仍需':!target?'无需申请':
      used==null?'等待访问':!used?'核对客户端请求范围':'已匹配'
    return {code,label,target,granted,used,action}
  })
}

export function nextAccessStep(g:Access,goal:string[],tools:McpTool[],now:number){
  if(!goal.length)return '先选择并保存实际需要的权限'
  if(!(Number(g.refresh_expires)>now)||!aligned(g.scopes,goal))
    return '在 ChatGPT 重新连接 FinanceDesk，核对授权页与下表目标，保留原连接直到新连接验证成功'
  if(!(Number(g.last_access_expires)>now))
    return '刷新授权仍有效，先让客户端续期并请求目录。若持续失败再重新连接'
  if(!aligned(g.last_access_scopes,goal))
    return '最近访问权限与目标不符，检查客户端申请范围并重新获取访问令牌'
  const check=jointReview(g,goal,tools,now)
  if(!check.ready)return '在同一连接刷新工具列表，核对实际返回数和缺少的工具'
  if(!check.prepared)return '核对客户端定义后执行完整的严格 dry_run=true 预检，不得用正式提交试探'
  if(!check.complete)return '等待同一连接下一次正常授权的正式任务，核对新增版本和回执。勿为验收额外试投'
  return goal.includes('reports.write')?'已核对四项连接证据。具体稿件请在发布中心核对日期、版本和质量':'目录验收通过，无需投递预检'
}

export function protocolHint(usage?:Usage) {
  const item=usage?.publication
  if(!item?.missing)return '尚无可核对的投递协议记录'
  if(item.missing.length)return '疑似旧版协议，最近请求缺少或不符合 '+item.missing.join('、')+'。请对比客户端定义，勿降级试投'
  if(item.receipt==='unknown')return '回执不完整，无法确认归档，请核对站内记录'
  if(!item.ok)return '请求参数齐全，执行失败，请核对回执'
  if(item.receipt==='test')return '测试稿回执，不计正式投递'
  if(item.receipt==='duplicate')return '重复请求，未新增正式版本'
  if(!item.strict)return '参数齐全，最近请求未开启严格模式'
  if(item.thresholds===false)return '严格请求未达到正式保护要求，请检查各时段阈值'
  return item.preview?'最近严格预检成功':'最近严格提交成功，预检须另行核对'
}

export function jointReview(g:Access,goal:string[],tools:McpTool[],now:number){
  const review=accessReview(g,goal,tools,now)
  const check=g.usage?.preflight
  const needsPreview=goal.includes('reports.write')
  const verified=check?.tool==='publish_daily_report'&&check.preview===true&&check.ok&&check.strict&&
    (check.receipt===undefined||check.receipt==='preview')&&
    check.thresholds===true&&check.missing?.length===0&&aligned(check.scopes,goal)&&check.time>=(g.usage?.discovery?.time??Infinity)
  const last=g.usage?.publication
  const regression=!!(needsPreview&&last&&!last.preview&&check&&last.time>=check.time&&
    (!last.strict||last.missing?.length!==0||last.thresholds!==true))
  // The publication is the last observed attempt for this grant. Refreshing
  // the catalog or starting another preview opens a fresh verification cycle.
  const prepared=review.ready&&!regression&&(!needsPreview||!!verified)
  const warning=!!g.usage?.protocol_warning
  const formal=!!(prepared&&needsPreview&&!warning&&check&&last&&last.tool==='publish_daily_report'&&
    last.time>=check.time&&last.preview===false&&last.ok&&last.strict&&last.thresholds===true&&
    last.missing?.length===0&&aligned(last.scopes,goal)&&
    (last.receipt==='created'||last.receipt==='updated'))
  const complete=prepared&&(!needsPreview||formal)
  const stages=[
    {name:'授权权限',status:review.authorized?'通过':'待核对'},
    {name:'实际目录',status:review.ready?'通过':'待核对'},
    {name:'严格预检',status:!needsPreview?'不适用':prepared?'通过':'待验证'},
    {name:'正式投递',status:!needsPreview?'不适用':warning?'旧协议待复核':formal?'通过':'待验证'},
  ]
  const detail=regression?'预检后的提交协议不完整，请更新客户端后重新预检':
    !review.ready?review.reason+'，请完成授权与目录核对':!needsPreview?'无投递权限，跳过协议预检':
    !prepared?'请在同一授权刷新目录后，显式填写全部参数并按保护阈值通过严格预检':
    warning?'严格预检已通过，仍有旧协议提交待复核':
    !formal?'严格预检已通过，等待下一次正式新增或修订回执':'四项均已核对，正式投递协议通过'
  return {...review,prepared,formal,complete,stages,detail}
}
