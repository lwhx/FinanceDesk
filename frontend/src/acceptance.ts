import type { Build, Runtime } from './deployment'
import { catalogIssues, validPublicationSchema, type PublicationSchema, type McpTool } from './mcpScopes.ts'
import { labels, qualityLabels } from './sections.ts'
import { sessions, sessionTitle } from './marketSessions.ts'
import { finding, metrics, metricCoverage, verificationCoverage, type Review } from './recheck.ts'
import { diagnosis, backupReminder } from './deployment.ts'
import { activeIncidentGroups } from './monitor.ts'
import { publicationFailures, gapBreakdown, publicationChecks, publicationLabels, type PublicationData } from './publications.ts'

export type Probes = {
  center?:PublicationData
  catalog?:{last_preview?:{success:boolean;strict:boolean;at:number;session:string;test:boolean};version:string; tools:McpTool[]; publication_schema?:PublicationSchema}
  review?:{items:Review[];more:boolean}
}
export type Destination = 'publications'|'monitor'|'governance'|'test'|'mcp'|'backup'|'calendar'

type Health = {title:string;status:string;note:string;action:Destination;level:'ok'|'warn'|'neutral'|'error'}

function reportHealth(reviewed:boolean, latest?:Review):Health {
  const base={title:'报告质量',action:'governance'} as const
  if (!reviewed) return {...base,status:'无法核验',note:'最新复检摘要缺失或异常',level:'neutral'}
  if (!latest?.quality) return {...base,status:'暂无正式报告',note:'有正式归档后可核验',level:'neutral'}
  const checked=verificationCoverage(latest.quality)
  const issues=finding(latest,0).issues.length
  const names={market_indices:'指数',sector_rankings:'板块',closes:'收盘价'}
  const details=metrics.flatMap(key=>{
    const n=metricCoverage(latest,key)
    if (!n || (n.total && n.usable===n.total)) return []
    return [names[key]+(!n.total?'无样本':'可用 '+n.usable+'/'+n.total)]
  })
  const warn=issues>0 || details.length>0 || checked.usable<checked.total
  const note=[latest.trade_date+' '+sessionTitle(latest.report_type)+' V'+latest.version,
    checked.total?'已核实 '+checked.usable+'/'+checked.total+' 个模块':'无适用模块',...details].join(' · ')
  return {...base,note,status:issues?issues+' 项提示':warn?'待核对':checked.total?'未见异常':'不适用',
    level:warn?'warn':checked.total?'ok':'neutral'}
}

const sections=Object.keys(labels).filter(name=>name!=='data_sources')
const sessionIds=sessions.map(s=>s.id)
const isDate=(d:unknown):d is string=>typeof d==='string' && /^\d{4}-\d\d-\d\d$/.test(d)
  && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().startsWith(d)
const strings=(v:unknown):v is string[]=>Array.isArray(v)&&v.every(s=>typeof s==='string' && !!s.trim())
const count=(n:number)=>Number.isSafeInteger(n)&&n>=0

function completeReview(review:Probes['review']) {
  if(!Array.isArray(review?.items) || typeof review.more!=='boolean')return false
  if(!review.items.length)return !review.more
  const row=review.items[0], q=row?.quality
  if(review.items.length!==1 || !q || !isDate(row.trade_date) || !sessionIds.includes(row.report_type)
    || !count(row.version) || !row.version || q.session!==row.report_type
    || q.closing_archive!==(q.session==='post_market') || !q.modules || !q.counts
    || Object.keys(q.modules).length!==sections.length || !strings(q.warnings) || !strings(q.empty_modules)
    || new Set(q.empty_modules).size!==q.empty_modules.length
    || !q.empty_modules.every(name=>sections.includes(name) && q.modules[name]!=='not_applicable'))return false
  const statuses=sections.map(name=>q.modules[name])
  if(!statuses.every(s=>typeof s==='string' && Object.hasOwn(qualityLabels,s))
    || !Object.keys(q.counts).every(s=>Object.hasOwn(qualityLabels,s))
    || !Object.keys(qualityLabels).every(s=>(Object.hasOwn(q.counts,s)?q.counts[s]:0)===statuses.filter(v=>v===s).length))return false
  const stats=q.statistics
  return typeof stats?.net_inflow==='boolean' && typeof stats.turnover==='boolean' && metrics.every(key=>{
    const n=stats[key]
    return !!n && count(n.usable) && count(n.total) && n.usable<=n.total
  })
}

function completeCenter(data:PublicationData|undefined, checkedAt?:number):data is PublicationData {
  if(!data?.plans || !isDate(data.today) || !count(data.now) || typeof data.timezone!=='string'
    || !Array.isArray(data.rows) || !Array.isArray(data.report_sessions)
    || !data.report_sessions.every(s=>sessionIds.includes(s))
    || !Array.isArray(data.alert_channels) || !Array.isArray(data.alert_sessions)
    || !Array.isArray(data.future_missing) || !data.future_missing.every(isDate)
    || (data.year_boundary && (!Array.isArray(data.year_boundary.missing) || !data.year_boundary.missing.every(isDate)))) return false
  try {
    const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:data.timezone})
    if(clock.format(data.now*1000)!==data.today || (checkedAt!=null && clock.format(checkedAt*1000)!==data.today))return false
  } catch {return false}
  const seen=new Set<string>()
  for(const row of data.rows){
    if(!isDate(row?.trade_date) || !sessionIds.includes(row.report_type) || !['open','closed','unknown'].includes(row.calendar)
      || typeof row.in_plan!=='boolean' || typeof row.overdue!=='boolean' || typeof row.monitor_enabled!=='boolean'
      || typeof row.planned!=='string' || typeof row.deadline!=='string' || !Object.hasOwn(publicationLabels,row.state)
      || (row.version!==null && (!count(row.version)||!row.version)))return false
    const key=row.trade_date+'/'+row.report_type
    if(seen.has(key))return false
    seen.add(key)
  }
  return sessionIds.every(id=>{
    const plan=data.plans[id]
    return typeof plan?.enabled==='boolean' && (plan.start_date===null || isDate(plan.start_date)) && seen.has(data.today+'/'+id)
  })
}

function fullWindow(center:PublicationData,days:number) {
  const byDay=new Map<string,Set<string>>()
  for (const row of center.rows) {
    if (!byDay.has(row.trade_date)) byDay.set(row.trade_date,new Set())
    byDay.get(row.trade_date)!.add(row.calendar)
  }
  return byDay.size===days && center.rows.length===days*sessionIds.length && Array.from({length:days},(_,i)=>
    new Date(Date.parse(center.today)-i*86400000).toISOString().slice(0,10)
  ).every(day=>byDay.get(day)?.size===1)
}

export function acceptance(web:Build, server:Runtime|null, results:Probes,days=7) {
  const checks:{title:string;ok:boolean}[]=[]
  const todo:{title:string;action:Destination;year?:number;urgent:boolean}[]=[]
  const add=(title:string,action:Destination,year?:number,urgent=false)=>todo.push({title,action,year,urgent})
  const info=server?.acceptance
  const {catalog,center,review}=results
  const ready=catalog?.version===web.version && !catalogIssues(catalog.tools).length && validPublicationSchema(catalog.publication_schema)
  const migrated=info?.schema_expected==='0018_oauth_access_scope' && info.schema_current===true
  checks.push({title:'版本与构建',ok:!diagnosis(web,server)},
    {title:'数据库 '+(info?.schema_expected || ''),ok:migrated},
    {title:'MCP 目录'+(ready?' '+catalog.tools.length+' 项':''),ok:ready})
  if (!migrated) add('数据库迁移版本尚未确认','monitor',undefined,true)
  if (!ready) add('核对 MCP 服务版本、全部工具参数和权限','mcp',undefined,true)
  const latest=review?.items?.[0]
  const reviewed=completeReview(review)
  checks.push({title:'最新报告复检'+(reviewed && !latest?'（空库）':''),ok:reviewed})
  if (!reviewed) add('最新报告复检读取异常','governance',undefined,true)
  else if (latest) {
    const count=finding(latest,0).issues.length
    if (count) add(latest.trade_date+' 最新报告有 '+count+' 项质量提示（含空缺模块）','governance')
  }
  if (info?.open_tasks) add('跟进 '+info.open_tasks+' 项未归档的行情补全任务','governance')
  const groups=activeIncidentGroups({active_by_kind:info?.active_by_kind,incidents:[]})
  if (groups.length) add('未恢复告警 · '+groups.map(g=>g.title+' '+g.count).join('、'),'monitor',undefined,true)
  const valid=completeCenter(center,info?.checked_at)
  const week=valid && fullWindow(center,days)
  checks.push({title:'近 '+days+' 天三时段发布记录',ok:week})
  const publication:Health={title:'自动发布',action:'publications',status:'无法核验',note:'发布中心响应缺失或异常',level:'neutral'}
  if (!valid) add('发布中心响应不完整，请重查','publications',undefined,true)
  else {
    const gaps=gapBreakdown(center.rows)
    const {failed,expired,appointments,rejected}=publicationFailures(center.rows)
    if (!week) add('近 '+days+' 天应有 '+(days*3)+' 个时段且每天日历状态一致，请刷新核对','publications',undefined,true)
    if (expired) add('近 '+days+' 天推送队列超时 '+expired+' 份','publications',undefined,true)
    if (appointments) add('预约失败且未归档 '+appointments+' 份','publications',undefined,true)
    if (rejected) add('投递退回且未归档 '+rejected+' 份','publications',undefined,true)
    if (gaps.missing) add('近 '+days+' 天计划内超期缺报 '+gaps.missing+' 份','publications',undefined,true)
    if (gaps.unconfirmed) add('近 '+days+' 天有 '+gaps.unconfirmed+' 个时段计划待核对','publications')
    if (failed) add('近 '+days+' 天最新版本推送失败 '+failed+' 份','publications',undefined,true)
    const missing=new Set([...(center.future_missing??[]),...(center.year_boundary?.missing??[])])
    for (const row of center.rows) if (row.calendar==='unknown') missing.add(row.trade_date)
    if (missing.size) {
      const day=[...missing].sort()[0]
      add('日历待补 '+missing.size+' 天（含跨年检查），最早 '+day,'calendar',Number(day.slice(0,4)))
    }
    const issues=publicationChecks(center).filter(item=>item.issues.length)
    if (issues.length) add('核对发布配置 · '+issues.map(item=>item.title).join('、'),'publications')
    const active=groups.find(g=>g.action==='publications')?.count??0
    const enabled=sessionIds.some(id=>center.plans[id].enabled)
    const due=center.rows.filter(row=>row.in_plan && row.calendar==='open' && (row.overdue || row.version!==null))
    const alarms=[
      gaps.missing && '超期缺报 '+gaps.missing+' 份',
      failed && '推送失败 '+failed+' 份',
      expired && '推送超时 '+expired+' 份',
      appointments && '预约失败未归档 '+appointments+' 份',
      rejected && '退回未归档 '+rejected+' 份',
      active && '未恢复告警 '+active+' 项',
      center.worker_running===false && '后台服务未运行',
    ].filter(Boolean)
    const hints=[
      !week && '近 '+days+' 天时段记录不完整或日历不一致',
      gaps.unconfirmed && '计划待核对 '+gaps.unconfirmed+' 个时段',
      missing.size && '日历待补 '+missing.size+' 天',
      issues.length && '配置待核对 '+issues.length+' 个时段',
      typeof center.worker_running!=='boolean' && '后台状态未知',
      !info?.active_by_kind && '告警状态未知',
    ].filter(Boolean)
    publication.level=alarms.length?'error':hints.length?'warn':enabled && due.length?'ok':'neutral'
    publication.status=alarms.length?'需处理':hints.length?'待核对':!enabled?'未启用计划':!due.length?'暂无到期样本':'未见异常'
    publication.note=['近 '+days+' 天站内记录',...alarms,...hints,
      '计划内已归档 '+due.filter(row=>row.version!==null).length+' 份'].join(' · ')
  }
  if (server?.pending_tests?.days) add('有历史测试稿待迁移 · '+server.pending_tests.days+' 天，请先备份','test')
  const reminder=backupReminder(server?.backup)
  if (reminder) add(reminder,'backup')
  const passed=checks.filter(c=>c.ok).length
  const health:Health[]=[
    {title:'升级验收',action:'monitor',status:passed===checks.length?'基础检查通过':'待核对',
      level:passed===checks.length?'ok':'error',
      note:diagnosis(web,server) || (passed===checks.length?'网页、服务与容器构建一致':checks.filter(c=>!c.ok).map(c=>c.title).join('、'))},
    reportHealth(reviewed,latest),publication,
  ]
  return {health,checks,todo:todo.sort((a,b)=>Number(b.urgent)-Number(a.urgent))}
}
