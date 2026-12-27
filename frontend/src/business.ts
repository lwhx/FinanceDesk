import {everAutomatic,latestAutomatic,capability,centerChannel,expectation} from './deliveryAudit.ts'
import {sessions,type MarketSession} from './marketSessions.ts'
import {gapKind,gapBreakdown,deliveryLabels,type PublicationData,type Slot} from './publications.ts'
import type {Incident} from './monitor.ts'

const origins={mcp:'MCP',scheduled:'站内定时',manual:'手动',unknown:'来源待确认'}
export function traceSlot(row:Slot){
  const archived=!!row.version
  const origin=row.archive_source??'unknown'
  const automatic=latestAutomatic(row)
  const gap=gapKind(row)
  const task=gap==='unconfirmed'?'计划待核对':row.schedule?.status==='running'?'预约执行中':row.schedule?'已预约':
    row.schedule_failed?'有预约失败记录':row.migration_pending?'待迁移测试稿':
    row.state==='rejected'?'投递被拒':row.state==='test_only'?'仅测试稿':gap==='missing'?'超期未归档':'未见进行中预约'
  const receipt=row.delivery?.status??'unknown'
  return {automatic,ever:everAutomatic(row),task,archive:archived?origins[origin]+' V'+row.version:'无正式稿',
    receipt:archived?deliveryLabels[receipt]??'回执未知':'—',accepted:archived&&receipt==='accepted',
    prior:row.delivery_history?.some(e=>e.status==='accepted'&&e.version!==row.version)??false}
}
export function reconcile(data:PublicationData,id:MarketSession){
  const subscribed=data.report_sessions.includes(id)
  const rows=data.rows.filter(r=>r.report_type===id)
  const gaps=gapBreakdown(rows)
  const items=rows.filter(r=>(r.version||r.schedule||r.schedule_failed||
      r.migration_pending||r.state==='rejected'||r.state==='test_only'||r.overdue||r.gap_kind==='unconfirmed'))
    .map(r=>({...traceSlot(r),day:r.trade_date,overdue:gapKind(r)==='missing',version:r.version}))
    .sort((a,b)=>b.day.localeCompare(a.day))
  const archives=items.filter(i=>i.version)
  const latest=archives[0]
  const push=!subscribed?'未订阅':data.serverchan_state!=='configured'?'通道待检查':
    !latest?'等待正式稿':latest.accepted?'最新版本平台已受理':
    latest.prior?'仅见其他版本已受理，当前版待核对':(latest.version??0)>1&&!data.report_updates?'当前仅订阅首版，请核对修订记录':'最新版 · '+latest.receipt
  return {items,latest,push,subscribed,ever:archives.filter(i=>i.ever).length,
    ability:capability(centerChannel(data),id),scope:data.plans?.[id]?expectation(data,id).label:'计划待核对',archived:archives.length,automatic:archives.filter(i=>i.automatic).length,
    overdue:gaps.missing,unconfirmed:gaps.unconfirmed,accepted:archives.filter(i=>i.accepted).length}
}
export function businessRows(data:PublicationData){
  return sessions.map(s=>({...s,...reconcile(data,s.id)}))
}

// An expired incident is not evidence of recovery. Keep every episode for audit.
export function incidentTimeline(rows:Incident[]){
  const groups=new Map<string,Incident[]>()
  for(const row of new Map(rows.map(r=>[r.id,r])).values()){
    const key=JSON.stringify([row.kind,row.incident_key,row.subject])
    if(!groups.has(key))groups.set(key,[])
    groups.get(key)!.push(row)
  }
  return [...groups.values()].map(items=>{
    items.sort((a,b)=>b.first_seen-a.first_seen||b.id-a.id)
    const active=items.find(i=>i.state==='active')
    const resolved=items.filter(i=>i.state==='resolved'&&i.finished_at!=null)
    return {latest:active??items[0],episodes:items.length,active:!!active,
      recovered:resolved.length,lastRecovery:Math.max(0,...resolved.map(i=>i.finished_at!))||null}
  }).sort((a,b)=>Number(b.active)-Number(a.active)||b.latest.last_seen-a.latest.last_seen)
}
