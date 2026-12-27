import {archiveStamp} from './time.ts'

export type Evidence={trade_date:string;is_open:number;provider:string|null;tool:string|null;acquired_at:string|null}
export type CalendarRange={sources:Evidence[];start_date:string;end_date:string;missing:string[]}

export function credible(value:string|null){
  return !!value?.trim()&&!/^(未知|待补|待核实|暂无|unknown|n\/a|null|none|未提供|[-—]+)$/i.test(value.trim())
}

export function evidenceState(s:Evidence,now=Date.now()){
  if(s.provider===null&&s.tool===null&&s.acquired_at===null)return 'missing'
  return credible(s.provider)&&credible(s.tool)&&s.acquired_at&&archiveStamp(s.acquired_at)&&
    Date.parse(s.acquired_at)<=now?'recorded':'invalid'
}

export function calendarAudit(range:CalendarRange,now=Date.now()){
  const years=new Map<string,{year:string;days:number;known:number;missing:string[];recorded:number;noSource:Evidence[];invalid:Evidence[]}>()
  const gaps=new Set(range.missing)
  const known=new Map(range.sources.map(s=>[s.trade_date,s]))
  for(let t=Date.parse(range.start_date);t<=Date.parse(range.end_date);t+=86400000){
    const date=new Date(t).toISOString().slice(0,10),year=date.slice(0,4)
    const row=years.get(year)??{year,days:0,known:0,missing:[],recorded:0,noSource:[],invalid:[]}
    row.days++
    const s=known.get(date)
    if(gaps.has(date)||!s)row.missing.push(date)
    else{
      row.known++
      const state=evidenceState(s,now)
      if(state==='missing')row.noSource.push(s)
      else if(state==='recorded')row.recorded++
      else row.invalid.push(s)
    }
    years.set(year,row)
  }
  return [...years.values()]
}

export function calendarFocus(d?:{today:string;future_missing:string[];year_boundary?:{missing:string[]}|null},fallback=''){
  const earliest=[...(d?.future_missing??[]),...(d?.year_boundary?.missing??[])].sort()[0]
  return Number((earliest||d?.today||fallback).slice(0,4))
}
