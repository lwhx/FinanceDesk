import {everAutomatic,latestAutomatic,expectation} from './deliveryAudit.ts'
import {gapKind,type Slot,type PublicationData} from './publications.ts'
import {sessions} from './marketSessions.ts'
import type {ReportKey} from './recheck.ts'

export type {TemplateVerdict as Verdict} from './api'
import type {TemplateVerdict as Verdict} from './api'
export type Batch={items:(ReportKey & {quality:Verdict|null})[];snapshot:string;more:boolean}
export type Reviews=Map<string,Verdict|null>
export const slotId=(r:Pick<Slot,'trade_date'|'report_type'|'version'>)=>[r.trade_date,r.report_type,r.version].join('/')
export function archiveScope(d:PublicationData){
  return JSON.stringify([d.start_date,d.end_date,d.market_revision,
    d.rows.filter(r=>r.version).map(r=>[slotId(r),r.archived_at,r.calendar])])
}

// Never show a partial scan as an all-clear. The index can change before
// the first page arrives, or while the operator is looking at the history.
export async function reviewPeriod(d:PublicationData,read:(url:string)=>Promise<Batch>,active:()=>boolean){
  const keys=new Set(d.rows.filter(r=>r.version).map(slotId))
  const checked:Reviews=new Map()
  let snapshot=''
  while(checked.size<keys.size){
    const q=new URLSearchParams({start_date:d.start_date,end_date:d.end_date,limit:'10',
      offset:String(checked.size),acceptance:'true'})
    if(snapshot)q.set('snapshot',snapshot)
    const batch=await read('/report-recheck?'+q)
    if(!active())return
    if(!batch.snapshot||(snapshot&&batch.snapshot!==snapshot)||!batch.items.length)throw Error('changed')
    snapshot=batch.snapshot
    for(const r of batch.items){
      const key=slotId(r)
      if(!keys.has(key)||checked.has(key))throw Error('changed')
      checked.set(key,r.quality)
    }
    if(batch.more!==(checked.size<keys.size))throw Error('changed')
  }
  return checked
}
const labels={market_indices:'指数',sector_rankings:'板块',closes:'收盘价'}
export function qualityNote(q:Verdict|null){
  if(!q)return '无法解析，先检查归档原文'
  const reasons=[
    ...q.failed.map(k=>labels[k]+(q.zero_usable.includes(k)?'无可用记录':'未达标')),
    q.evidence_missing&&'行级证据缺 '+q.evidence_missing+' 项'+(q.inherited_rows?'（涉及 '+q.inherited_rows+' 行继承模块依据）':''),
    !q.verified&&'无已核实有效模块',q.empty&&q.empty+' 个空模块',
    q.warnings&&q.warnings+' 项警告',q.exclusions&&q.exclusions+' 组排除项',
  ].filter(Boolean)
  return reasons.join(' · ')||'请核对完整度和核实率'
}

export function reviewQueue(rows:Slot[],checks:Reviews){
  const tasks:{slot:Slot;action:'迁移核对'|'补报'|'复检修订'|'核对预约';note:string}[]=[]
  for(const slot of rows){
    const id=slotId(slot)
    if(slot.migration_pending)tasks.push({slot,action:'迁移核对',note:'先备份并检查历史测试版本'})
    else if(slot.version&&checks.has(id)){
      const q=checks.get(id)??null
      if(!q?.met)tasks.push({slot,action:'复检修订',note:qualityNote(q)})
    }else if(gapKind(slot)==='missing'){
      if(slot.schedule)tasks.push({slot,action:'核对预约',note:'已有预约，避免重复投递'})
      else tasks.push({slot,action:'补报',note:slot.state==='rejected'?'投递被退回':slot.schedule_failed?'预约失败':'计划内超期未入库'})
    }
  }
  return tasks
}

export function alertAudit(d:PublicationData){
  return sessions.map(s=>{
    const rows=d.rows.filter(r=>r.report_type===s.id)
    const active=rows.filter(r=>r.missing_alert)
    const unconfirmed=active.filter(r=>gapKind(r)==='unconfirmed')
    const gaps=rows.filter(r=>gapKind(r)==='missing')
    const missing=gaps.filter(r=>r.missing_alert).length
    const automatic=rows.filter(everAutomatic).length
    const latest=rows.filter(latestAutomatic).length
    const monitored=!!rows[0]?.monitor_enabled
    const scope=expectation(d,s.id)
    const planned=scope.required
    const other=active.length-missing-unconfirmed.length
    const appointment=rows.some(r=>r.schedule)
    const advice=[
      !planned&&monitored&&(d.plans_revision==='initial'?'监控已开启，请确认交付方式和实际起始日':'当前计划外仍监控，核对检查规则'),
      unconfirmed.length>0&&'有告警尚未确认计划，请先核对交付时段与起始日',
      other>0&&'另有 '+other+' 组告警，请核对范围和最新恢复状态',
      planned&&!monitored&&'当前计划内未监控，核对截止时间与规则',
      planned&&monitored&&!automatic&&!appointment&&gaps.length>0&&'本期无自动入库或有效预约，请核对外部任务',
      gaps.length>missing&&'部分缺报无活动告警，请核对监控窗口',
    ].filter(Boolean).join('。')
    return {...s,automatic,latest,scope:scope.label,missing,planned,monitored,advice,alerts:active.length,
      days:active.map(r=>r.trade_date),unconfirmed:unconfirmed.length}
  })
}
