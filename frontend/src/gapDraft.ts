import {classifyGaps, type SavedTask, type TaskIssue} from './marketRepair.ts'

// Bind a temporary plan to its exact date/symbol range, and a saved task to
// its creation time too. Filtering/reordering the displayed rows is harmless.
export function draftKey(task:SavedTask){
  const symbols=task.symbols.map(s=>s.market+s.code).sort()
  return 'financedesk:gap-draft:v1:'+JSON.stringify([task.id,task.created_at,task.start_date,task.end_date,symbols])
}

export function gapDraft(key:string,items:TaskIssue[],raw:string){
  if(!raw.trim()||raw.length>500000)throw Error('请先填写待保存的分类依据。')
  classifyGaps(items,raw)
  return JSON.stringify({key,raw,at:new Date().toISOString()})
}

export function openDraft(key:string,items:TaskIssue[],stored:string){
  const value=JSON.parse(stored)
  if(!value||value.key!==key||typeof value.raw!=='string'||!value.raw.trim()||value.raw.length>500000||
     typeof value.at!=='string'||!Number.isFinite(Date.parse(value.at)))throw Error('草稿范围或内容无效。')
  const raw:string=value.raw
  // A quote can have arrived or become disputed since saving. Leave such
  // records visible for review, but never remove them from current gaps.
  const eligible=new Set(items.filter(i=>i.reasons.length===1&&i.reasons[0]==='close_missing').map(i=>i.symbol+'/'+i.day))
  const stale=raw.split(/\r?\n/).filter(s=>s.trim()).flatMap((line,i)=>{
    const [symbol,day]=line.split(/[,，]/).map(s=>s.trim())
    return eligible.has(symbol+'/'+day)?[]:[i+1]
  })
  return {raw,at:value.at as string,stale}
}
