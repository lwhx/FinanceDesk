import {scopeDiff} from './mcpScopes.ts'
type ToolEvent={time:number;tool:string;ok:boolean;scopes:string[];count:number;preview:boolean;strict?:boolean;missing?:string[]}
export type Usage={call?:ToolEvent;discovery?:ToolEvent;publication?:ToolEvent}
type Access={ref:string;refresh_expires:number|null;scopes?:string[];usage?:Usage;last_access_scopes?:string[]|null;last_access_expires?:number|null}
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
