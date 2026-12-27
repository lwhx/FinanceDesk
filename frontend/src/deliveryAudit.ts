import type {MarketSession} from './marketSessions.ts'
import type {PublicationData,PublicationDraft,Slot} from './publications.ts'
import {sessions} from './marketSessions.ts'

export function latestAutomatic(row:Slot){
  return !!row.version&&(row.archive_source==='mcp'||row.archive_source==='scheduled')
}

// A manual revision changes the current source, not the fact that a previous
// version was delivered automatically. A test or duplicate is not delivery.
export function everAutomatic(row:Slot){
  return !!row.version&&(row.submission?.automated_archive===true||latestAutomatic(row))
}

export function expectation(d:PublicationData,id:MarketSession){
  const plan=d.plans[id]
  const inferred=d.plans_revision==='initial'
  const first=d.diagnostics?.[id]?.mcp?.first_day
  const start=inferred?first:plan.start_date
  if(!plan.enabled)return {label:'仅聊天或不归档',required:false,start:null}
  if(inferred&&!start)return {label:'交付方式待确认，未推断持续归档',required:false,start:null}
  const required=!start||start<=d.today
  return {required,start,label:(inferred?'按首次 MCP 入库推断 · ':'')+
    (start?start+' 起':'全部日期')+(required?'归档':'归档，尚未生效')}
}

// Preserve the other sessions' inferred dates when converting to explicit plans.
// A new date is an editable proposal, never an automatic change to production.
export function proposal(d:PublicationData,draft:PublicationDraft,fallback:string){
  for(const s of sessions){
    const plan=draft.plans[s.id]
    if(!plan.enabled||plan.start_date)continue
    plan.start_date=d.diagnostics?.[s.id]?.mcp?.first_day||fallback||d.today
  }
}

export type PushState={
  state?:string;enabled?:boolean;worker?:boolean;used?:number;limit?:number;updates?:boolean
  subscriptions?:string[]
}
export function capability(ctx:PushState,id:MarketSession){
  const counted=Number.isInteger(ctx.used)&&Number.isInteger(ctx.limit)&&Number(ctx.limit)>0&&Number(ctx.used)>=0
  const left=counted?Math.max(Number(ctx.limit)-Number(ctx.used),0):null
  const subscribed=ctx.subscriptions?.includes(id)===true
  const block=!ctx.subscriptions?'订阅状态未知':!subscribed?'未订阅':
    ctx.enabled===false||ctx.state==='disabled'?'外发关闭':!ctx.state?'通道状态未知':
    ctx.state!=='configured'?'请检查 Server酱 凭据':ctx.worker===false?'通知后台未运行':
    ctx.worker!==true?'后台状态未知':left===null?'额度待核对':left===0?'今日共享额度已用完':''
  const ready=!block
  return {left,subscribed,ready,label:ready?(ctx.updates?'首版和修订可发送':'仅首版可发送'):
    (subscribed?'已订阅，':'')+block}
}
export function centerChannel(d:PublicationData):PushState{
  return {state:d.serverchan_state,subscriptions:d.report_sessions,worker:d.worker_running,
    updates:d.report_updates,used:d.attempts_today,limit:d.daily_limit}
}
