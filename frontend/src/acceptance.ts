import type { Build, Runtime } from './deployment'
import type { McpTool } from './mcpScopes'
import type { Review } from './recheck'
import { diagnosis, backupReminder } from './deployment.ts'
import { activeIncidentGroups } from './monitor.ts'
import { hasGap, publicationChecks, type PublicationData } from './publications.ts'

export type Probes = {
  center?:PublicationData
  catalog?:{version:string; tools:McpTool[]}
  review?:{items:Review[]}
}
export type Destination = 'publications'|'monitor'|'governance'|'test'|'mcp'|'backup'|'calendar'

export function acceptance(web:Build, server:Runtime|null, results:Probes) {
  const checks:{title:string;ok:boolean}[]=[]
  const todo:{title:string;action:Destination;year?:number}[]=[]
  const add=(title:string,action:Destination,year?:number)=>todo.push({title,action,year})
  const info=server?.acceptance
  const {catalog,center,review}=results
  const publication=catalog?.tools?.find?.(t=>t.name==='publish_daily_report')
  const ready=catalog?.version===web.version && Array.isArray(catalog.tools)
    && ['dry_run','require_clean','min_completeness','min_verified'].every(p=>publication?.parameters?.includes(p))
    && ['sync_trading_calendar','get_market_backfill_plan','sync_price_history'].every(name=>catalog.tools.some(t=>t.name===name))
  checks.push({title:'版本与构建',ok:!diagnosis(web,server)},
    {title:'数据库 '+(info?.schema_expected || ''),ok:!!info?.schema_current},
    {title:'MCP 目录'+(ready?' '+catalog.tools.length+' 项':''),ok:ready})
  if (!info?.schema_current) add('数据库迁移版本尚未确认','monitor')
  if (!ready) add('核对 MCP 服务版本、投递参数与行情工具','mcp')
  const latest=review?.items?.[0]
  const reviewed=Array.isArray(review?.items) && (!review.items.length || !!latest?.quality)
  checks.push({title:'最新报告复检'+(reviewed && !latest?'（空库）':''),ok:reviewed})
  if (!reviewed) add('最新报告复检读取异常','governance')
  else if (latest?.quality?.warnings?.length) add(latest.trade_date+' 最新报告有 '+latest.quality.warnings.length+' 项质量提示','governance')
  if (info?.open_tasks) add('跟进 '+info.open_tasks+' 项未归档的行情补全任务','governance')
  const groups=activeIncidentGroups({active_by_kind:info?.active_by_kind,incidents:[]})
  if (groups.length) add('未恢复告警 · '+groups.map(g=>g.title+' '+g.count).join('、'),'monitor')
  const valid=!!center?.plans && Array.isArray(center.rows) && Array.isArray(center.report_sessions)
    && ['pre_market','intraday','post_market'].every(id=>center.rows.some(r=>r.report_type===id && center.plans[r.report_type]))
  checks.push({title:'三时段发布记录',ok:valid})
  if (!valid) add('发布中心响应不完整，请重查','publications')
  else {
    const gaps=center.rows.filter(hasGap)
    const failed=center.rows.filter(row=>row.delivery?.status==='failed')
    if (gaps.length) add('近 7 天计划内超期缺报 '+gaps.length+' 份','publications')
    if (failed.length) add('近 7 天最新版本推送失败 '+failed.length+' 份','publications')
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
  return {checks,todo}
}
