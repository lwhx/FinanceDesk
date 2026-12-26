import type { Build, Runtime } from './deployment'
import { catalogIssues, validPublicationSchema, type PublicationSchema, type McpTool } from './mcpScopes.ts'
import { labels, qualityLabels } from './sections.ts'
import { sessions } from './marketSessions.ts'
import { finding, metrics, type Review } from './recheck.ts'
import { diagnosis, backupReminder } from './deployment.ts'
import { activeIncidentGroups } from './monitor.ts'
import { gapBreakdown, publicationChecks, publicationLabels, type PublicationData } from './publications.ts'

export type Probes = {
  center?:PublicationData
  catalog?:{version:string; tools:McpTool[]; publication_schema?:PublicationSchema}
  review?:{items:Review[];more:boolean}
}
export type Destination = 'publications'|'monitor'|'governance'|'test'|'mcp'|'backup'|'calendar'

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

export function acceptance(web:Build, server:Runtime|null, results:Probes) {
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
  checks.push({title:'当天三时段发布记录',ok:valid})
  if (!valid) add('发布中心响应不完整，请重查','publications',undefined,true)
  else {
    const gaps=gapBreakdown(center.rows)
    const failed=center.rows.filter(row=>row.delivery?.status==='failed')
    if (gaps.missing) add('近 7 天计划内超期缺报 '+gaps.missing+' 份','publications',undefined,true)
    if (gaps.unconfirmed) add('近 7 天有 '+gaps.unconfirmed+' 个时段计划待核对','publications')
    if (failed.length) add('近 7 天最新版本推送失败 '+failed.length+' 份','publications',undefined,true)
    const missing=new Set([...(center.future_missing??[]),...(center.year_boundary?.missing??[])])
    if (center.rows.some(row=>row.trade_date===center.today && row.calendar==='unknown')) missing.add(center.today)
    if (missing.size) {
      const day=[...missing].sort()[0]
      add('日历待补 '+missing.size+' 天（含跨年检查），最早 '+day,'calendar',Number(day.slice(0,4)))
    }
    const issues=publicationChecks(center).filter(item=>item.issues.length)
    if (issues.length) add('核对发布配置 · '+issues.map(item=>item.title).join('、'),'publications')
  }
  if (server?.pending_tests?.days) add('有历史测试稿待迁移 · '+server.pending_tests.days+' 天，请先备份','test')
  const reminder=backupReminder(server?.backup)
  if (reminder) add(reminder,'backup')
  return {checks,todo:todo.sort((a,b)=>Number(b.urgent)-Number(a.urgent))}
}
