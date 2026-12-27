import { archiveStamp } from './time.ts'
import { reasonLabels } from './qualityHints.ts'

export const quoteLabels: Record<string,string> = {
  open: '开盘', high: '最高', low: '最低', close: '收盘', volume: '成交量',
}

export type QuoteExclusion = {trade_date:string; version:number; reasons:string[]; conflict_fields?:string[]; by_section?:Partial<Record<"stock_daily"|"portfolio_snapshot",string[]>>}

export function priceConflict(fields?:string[]) {
  const labels = fields?.filter(key=>key!=='volume' && Object.hasOwn(quoteLabels,key))
  if(!labels?.length)return '同日价格冲突，已留空'
  const action = labels.includes('close') ? '收盘价及 K 线已留空' : '保留一致的收盘价，开高低已留空'
  return '同一证券多条有效报价的'+labels.map(key=>quoteLabels[key]+'价').join('、')+'冲突，'+action
}

export function exclusionNotice(rejected:QuoteExclusion|null, lastDay?:string) {
  if(!rejected)return ''
  const describe = (reasons:string[])=>reasons.map(reason=>reason==='price_conflict'
    ? priceConflict(rejected.conflict_fields) : Object.hasOwn(reasonLabels,reason) ? reasonLabels[reason] : '报价未通过核验')
  const grouped = (['stock_daily','portfolio_snapshot'] as const).flatMap(key=>{
    const issues=rejected.by_section?.[key]
    return issues?.length?[(key==='stock_daily'?'个股行情':'持仓快照')+'（'+describe(issues).join('、')+'）']:[]
  })
  const reasons=grouped.length?grouped:describe(rejected.reasons)
  const latest = lastDay ? '图中最近可用收盘价日期为 '+lastDay : '所选时段暂无可用收盘价'
  return rejected.trade_date+' 盘后 V'+rejected.version+' 的最新报价未采纳。'+reasons.join('。')+'。'+latest+'。'
}

export type FieldSource = {
  provider?:string; tool?:string; acquired_at?:string; legacy?:boolean
  section?:string; version?:number; source_ids?:string[]; row_index?:number
  original_unit?:string; multiplier?:number; original_field?:string
  contributors?:{id:string;provider?:string;tool?:string;acquired_at?:string}[]
}
export type QuoteEvidence = {field:string; value:string|number; source:FieldSource; reason?:string}
export function supplementReason(reason?:string){
  if(reason==='missing_source')return '缺少字段来源'
  if(reason==='invalid_close_time')return '采集时间不符合收盘要求'
  return '来源用途或证券类型与行情不符'
}
export function reviewVersion(entries:QuoteEvidence[]){
  return entries.find(e=>e.source.version)?.source.version
}
export function sourceLabel(source:FieldSource) {
  const kind = source.section === 'portfolio_snapshot' ? '持仓快照' : '个股行情'
  const row=source.row_index===undefined ? '' : '第 '+(source.row_index+1)+' 行'
  const origin = source.version ? [kind+' V'+source.version,row,...(source.contributors ? [] : source.source_ids ?? [])]
    : [source.legacy?'旧记录仅知最后来源':'补充日线']
  const details = source.contributors?.map(c => [c.id,c.provider,c.tool,c.acquired_at && archiveStamp(c.acquired_at)]
    .filter(Boolean).join(' · ')) ?? []
  const units:Record<string,string>={shares:'股',units:'份',lots:'手'}
  const unit = source.original_unit
  const conversion = unit ? '原单位 '+(units[unit]||unit)+(source.multiplier && source.multiplier>1?' × '+source.multiplier:'') : ''
  return [...origin,source.provider,source.tool,source.acquired_at && archiveStamp(source.acquired_at),...details,conversion]
    .filter(Boolean).join(' · ')
}

export function explicitSessions(input:string) {
  const seen = new Set<string>()
  const rows = input.trim().split(/\r?\n/)
  if(rows.length>732) throw new Error('每批最多 732 个日期。')
  return rows.map((row,index)=>{
    const match = /^(\d{4}-\d\d-\d\d)(?:\s*[,，]\s*|\s+)(开市|休市|1|0)$/.exec(row.trim())
    const day = match?.[1] ?? ''
    if(!match || day < '1990-01-01' || day > '2100-12-31' || !Number.isFinite(Date.parse(day))
      || new Date(day).toISOString().slice(0,10)!==day)
      throw new Error('第 '+(index+1)+' 行日期或状态无效。示例 2026-01-05 开市')
    if(seen.has(day)) throw new Error(day+' 重复，请核实后只保留一条。')
    seen.add(day)
    return {trade_date:day,is_open:['开市','1'].includes(match[2])}
  })
}

export type TaskSymbol = {market:string;code:string}
export type TaskScope = {symbols:TaskSymbol[];start_date:string;end_date:string}
export type SavedTask = TaskScope & {id:number;archived:boolean;created_at:string}
export const exemptions={suspended:'已核实停牌',before_listing:'上市前',after_delisting:'退市后'}
type Exemption=keyof typeof exemptions
export const taskReasons = {
  ...exemptions,
  calendar_missing:'日历未知', close_missing:'缺收盘价', ohlc_missing:'缺开高低',
  price_conflict:'价格冲突', volume_conflict:'成交量冲突',
}
type TaskReason = keyof typeof taskReasons
type SymbolIssue = Exclude<TaskReason,'calendar_missing'|Exemption>
export type SymbolStatus = TaskSymbol & Record<SymbolIssue,string[]> & {sessions:number;complete:number;conflict_fields?:Record<string,string[]>}
export type TaskProgress = Omit<SavedTask,'symbols'> & {
  symbols:SymbolStatus[]; total:number; complete:number; quotes_needed:number
  conflicts:number; calendar_missing:string[]; next_step:string; waiting:boolean
}

export function taskScope(text:string,start_date:string,end_date:string,today:string):TaskScope {
  const valid = (d:string)=>/^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d))
    && new Date(d).toISOString().slice(0,10)===d
  if(!valid(start_date)||!valid(end_date)||start_date<'1990-01-01'||end_date>today
    ||end_date<start_date||Date.parse(end_date)-Date.parse(start_date)>=366*86400000)
    throw new Error('请选择 1990 年以来、截至北京时间今天的连续 1 至 366 个自然日。')
  const codes = text.toUpperCase().split(/[\s,，、;；]+/).filter(Boolean)
  if(!codes.length||codes.length>20) throw new Error('每个任务可跟踪 1 至 20 只证券。')
  if(codes.some(c=>!/^(SH|SZ|BJ)[0-9]{6}$/.test(c)))
    throw new Error('请输入市场和六位代码，多个证券用空格或逗号分隔，如 SH588710 SZ000823。')
  if(new Set(codes).size!==codes.length) throw new Error('证券代码重复，请在同一市场仅保留一条。')
  return {start_date,end_date,symbols:codes.map(c=>({market:c.slice(0,2),code:c.slice(2)}))}
}

// A complete OHLC count alone says nothing about unknown calendar days,
// outstanding volume conflicts or today's still-open session.
export function taskStep(p:TaskProgress) {
  if(p.calendar_missing.length) return '先核对交易日历'
  if(p.quotes_needed) return '补录未复权日线'
  if(p.conflicts) return '复核量价冲突'
  if(p.waiting) return '等待今日收盘'
  if(!p.total) return '区间内无开市日'
  return p.next_step==='complete'&&p.total===p.complete ? '补全完成' : '待复核'
}

export type TaskIssue = {day:string;symbol:string;reasons:TaskReason[];fields?:string[];evidence?:string}
export function issueLabel(item:TaskIssue) {
  return item.reasons.map(r=>r==='price_conflict' && item.fields ? priceConflict(item.fields) : taskReasons[r]).join('、')
}
export function taskIssues(p:TaskProgress):TaskIssue[] {
  const issues:TaskIssue[]=p.calendar_missing.map(day=>({day,symbol:'',reasons:['calendar_missing']}))
  for(const s of p.symbols){
    const days = new Map<string,TaskReason[]>()
    for(const key of ['close_missing','ohlc_missing','price_conflict','volume_conflict'] as const){
      for(const day of s[key]){
        const reasons=days.get(day)??[]
        reasons.push(key)
        days.set(day,reasons)
      }
    }
    for(const [day,reasons] of days) {
      const fields=s.conflict_fields?.[day]
      issues.push({day,symbol:s.market+s.code,reasons,...(fields ? {fields} : {})})
    }
  }
  return issues.sort((a,b)=>a.day.localeCompare(b.day)||a.symbol.localeCompare(b.symbol))
}

export function repairTask(scope:TaskScope):string
export function repairTask(market:string,code:string,start_date:string,end_date:string):string
export function repairTask(input:TaskScope|string,code?:string,start?:string,end?:string) {
  const query = typeof input==='string'
    ? {start_date:start,end_date:end,symbols:[{market:input,code}]}
    : {start_date:input.start_date,end_date:input.end_date,symbols:input.symbols.map(({market,code})=>({market,code}))}
  return [
    '请用 FinanceDesk 的 get_market_backfill_plan 查询 '+JSON.stringify(query)+'。',
    '先核对未知日历并用 sync_trading_calendar 预览明确的开休市日期，缺失日历补齐后重新查询。',
    '从可用的同花顺等已授权数据源取得已收盘交易日的未复权行情，核对上市、停牌及成交量单位。无法核实时保留缺口，量价冲突单独列出，不覆盖原值。',
    '按来源分组用 sync_price_history 预览，每批最多 2000 条。日历和日线都只预览，先向我列出受影响日期、来源与冲突，等待确认后再携带对应的 confirmation 保存并复查。'
  ].join('\n')
}

export function holdingSymbols(rows:unknown):string[] {
  if (!Array.isArray(rows)) return []
  return [...new Set(rows.flatMap(row=>{
    if (!row || !['SZ','SH','BJ'].includes(row.market) || typeof row.code!=='string' || !/^\d{6}$/.test(row.code)) return []
    if ('quantity' in row) {
      const q=row.quantity
      if (!(typeof q==='number'||(typeof q==='string'&&/^\d+$/.test(q.trim()))) ||
          !Number.isSafeInteger(Number(q)) || Number(q)<=0) return []
    }
    return [String(row.market)+row.code]
  }))]
}

// Accept only the read-only request payload, never an uploaded confirmation.
export function calendarDraft(input:string,start:string,end:string,now=Date.now()){
  if(!input.trim()||input.length>131072)throw Error('请粘贴 128 KiB 以内的日历参数。')
  let data
  try{data=JSON.parse(input)}catch{throw Error('无法识别日历 JSON。')}
  const args=data?.params??data
  const body=args?.name==='sync_trading_calendar'?args.arguments:args
  const allowed=['provider','tool','acquired_at','status','sessions','dry_run']
  if(!body||Object.keys(body).some(k=>!allowed.includes(k))||
     body.status!=='verified'||('dry_run' in body&&body.dry_run!==true)||
     ![body.provider,body.tool].every(v=>typeof v==='string'&&v.trim().length&&v.length<=120)||
     !Array.isArray(body.sessions)||!body.sessions.length||body.sessions.length>732)
    throw Error('请使用已核实的 sync_trading_calendar 预检参数，不要粘贴提交凭据。')
  const acquired=body.acquired_at
  const instant=Date.parse(acquired)
  if(typeof acquired!=='string'||!/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:\d\d)$/.test(acquired)||
    !Number.isFinite(instant)||instant>now||new Date(acquired.slice(0,10)).toISOString().slice(0,10)!==acquired.slice(0,10))
    throw Error('请核实带时区的实际采集时间。')
  const text=body.sessions.map((s:{trade_date:string;is_open:boolean})=>{
    if(!s||typeof s.trade_date!=='string'||!/^\d{4}-\d\d-\d\d$/.test(s.trade_date)||
      typeof s.is_open!=='boolean'||Object.keys(s).length!==2||s.trade_date<start||s.trade_date>end)
      throw Error('每一天须在所选范围内且明确提供 trade_date 和布尔值 is_open。')
    return s.trade_date+','+(s.is_open?'开市':'休市')
  }).join('\n')
  explicitSessions(text)
  return {text,provider:body.provider.trim() as string,tool:body.tool.trim() as string,acquired_at:acquired,
    local:new Date(instant+28800000).toISOString().slice(0,19)}
}

export function combineCalendar(files:string[]){
  if(!files.length||files.length>24)throw Error('每次选择 1 至 24 份同来源清单。')
  const days=new Map<string,boolean>()
  for(const raw of files){
    for(const d of explicitSessions(raw)){
      if(days.has(d.trade_date)&&days.get(d.trade_date)!==d.is_open)throw Error(d.trade_date+' 开休市记录冲突，请核对来源。')
      days.set(d.trade_date,d.is_open)
    }
  }
  if(days.size>732)throw Error('每批最多 732 个日期。')
  return [...days.keys()].sort().map(day=>day+','+(days.get(day)?'开市':'休市')).join('\n')
}
export function monthCoverage(range:{start_date:string;end_date:string;missing:string[]},incoming:{trade_date:string}[]){
  const byMonth=new Map<string,{month:string;days:number;known:number;added:number;left:number}>()
  const gaps=new Set(range.missing),added=new Set(incoming.map(s=>s.trade_date))
  for(let t=Date.parse(range.start_date);t<=Date.parse(range.end_date);t+=86400000){
    const day=new Date(t).toISOString().slice(0,10),month=day.slice(0,7)
    const m=byMonth.get(month)??{month,days:0,known:0,added:0,left:0}
    m.days++
    if(!gaps.has(day))m.known++
    else if(added.has(day))m.added++
    else m.left++
    byMonth.set(month,m)
  }
  return [...byMonth.values()]
}
// Apply only explicit, sourced exclusions to missing prices in this view.
export function classifyGaps(items:TaskIssue[],raw:string){
  const records=new Map<string,{reason:Exemption;evidence:string}>()
  const labels=Object.entries(exemptions)
  const eligible=new Set(items.filter(i=>i.reasons.length===1&&i.reasons[0]==='close_missing').map(i=>i.symbol+'/'+i.day))
  for(const line of raw.split(/\r?\n/).filter(s=>s.trim())){
    const [symbol,day,kind,evidence,...extra]=line.split(/[,，]/).map(s=>s.trim())
    const key=symbol+'/'+day
    const reason=labels.find(([name,label])=>name===kind||label===kind||name==='suspended'&&kind==='停牌')?.[0] as Exemption|undefined
    if(!reason||!eligible.has(key)||!evidence||/^(未知|暂无|待核实|待补|unknown|n\/a|[-—]+)$/i.test(evidence)||evidence.length>150||records.has(key)||extra.length)
      throw Error('每行须提供唯一的缺收盘价证券、日期、原因及依据。冲突和已有报价不能豁免。')
    records.set(key,{reason,evidence})
  }
  return items.map(i=>{
    const r=records.get(i.symbol+'/'+i.day)
    return r?{...i,reasons:[r.reason],evidence:r.evidence}:i
  })
}

export function gapBatches(items:TaskIssue[]){
  const calendar=new Set<string>(),review:TaskIssue[]=[],quotes=new Map<string,Set<string>>()
  for(const item of items){
    if(!item.symbol){calendar.add(item.day);continue}
    if(item.reasons.some(r=>r.endsWith('_conflict')||r in exemptions)){review.push(item);continue}
    if(!quotes.has(item.symbol))quotes.set(item.symbol,new Set())
    quotes.get(item.symbol)!.add(item.day)
  }
  return {price_basis:'unadjusted',calendar:[...calendar].sort(),review,
    requests:[...quotes].map(([symbol,days])=>({symbol,dates:[...days].sort()}))}
}
