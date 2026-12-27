import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {businessRows,reconcile,traceSlot} from '../src/business.ts'
import {gapBreakdown} from '../src/publications.ts'
import {reportRoute} from '../src/monitor.ts'
import {jointReview} from '../src/accessCheck.ts'
import {coverageRate} from '../src/periodReports.ts'
import {backupStatus} from '../src/readiness.ts'

const component=name=>readFileSync(new URL('../src/components/'+name+'.vue',import.meta.url),'utf8')
test('home, health and publication center distinguish 3 confirmed gaps and 10 unconfirmed slots',()=>{
  const rows=['pre_market','intraday','post_market'].flatMap((report_type,i)=>
    Array.from({length:i===2?3:5},(_,n)=>({trade_date:'2026-12-'+(21+n),report_type,calendar:'open',
      version:null,in_plan:true,overdue:true,gap_kind:i===2?'missing':'unconfirmed'})))
  rows.push({...rows[0],in_plan:false,historical_gap:true,gap_kind:'outside'})
  const data={rows,report_sessions:[]}
  const home=businessRows(data)
  const health=gapBreakdown(rows)
  assert.deepEqual(health,{missing:3,unconfirmed:10,outside:1,historical:0})
  assert.equal(home.reduce((n,s)=>n+s.overdue,0),health.missing)
  assert.equal(home.reduce((n,s)=>n+s.unconfirmed,0),health.unconfirmed)
  assert.equal(reconcile(data,'pre_market').overdue,0)
  assert.equal(traceSlot(rows[0]).task,'计划待核对')
  for(const name of ['MonitorPanel','PublicationCenter'])assert.match(component(name),/gapBreakdown\(/)
  assert.equal((component('CalendarBatch').match(/<summary>逐月覆盖核验/g)||[]).length,1)
})
test('joint check needs current discovery followed by a successful strict preview on this grant',()=>{
  const scopes=['reports.write'],tools=[{name:'publish_daily_report',scopes}]
  const discovery={time:11,scopes,ok:true,count:1}
  const preview={time:12,tool:tools[0].name,ok:true,scopes,strict:true,thresholds:true,preview:true,missing:[]}
  const check=preflight=>jointReview({scopes,last_access_scopes:scopes,last_access_expires:25,refresh_expires:50,
    usage:{discovery,preflight,publication:preview}},scopes,tools,20).complete
  assert.equal(check(preview),true)
  assert.equal(check(undefined),false)
  for(const patch of [{time:10},{preview:false},{ok:false},{strict:false},{thresholds:false},{scopes:['reports.read']},{missing:['dry_run']}]){
    assert.equal(check({...preview,...patch}),false)
  }
})
test('coverage avoids a false percentage for unknown and empty periods',()=>{
  assert.equal(coverageRate(2,3),'覆盖率 66.7%')
  for(const n of [null,0])assert.doesNotMatch(coverageRate(0,n),/%/)
})
test('restore evidence stays scoped to the snapshot and environment',()=>{
  const state={local:{snapshot:'new',count:1},local_history:[{snapshot:'old',verified:true}]}
  assert.match(backupStatus(state).drill,/重新演练/)
  state.local_history[0].snapshot='new'
  const current=backupStatus(state)
  assert.match(current.drill,/通过/)
  assert.match(current.offsite,/未在本站验证/)
  assert.equal(current.ok,false)
})
test('ServerChan distinguishes historic acceptance and unsubscribed or unsent current versions',()=>{
  const session='post_market',trade_date='2026-12-25'
  const data={report_sessions:[session],notify_enabled:true,worker_running:true,channels:{serverchan:{state:'configured'}},
    latest_by_session:{[session]:trade_date},notifications:[{channel:'serverchan',kind:'report',report_type:session,version:1,trade_date,status:'accepted'}],
    report_diagnostics:{[session]:{version:2,trade_date,status:'unsubscribed'}}}
  const result=reportRoute(data,session)
  assert.equal(result.receipt,undefined)
  assert.equal(result.step,'未订阅时段')
  data.report_diagnostics[session].status='accepted'
  assert.match(reportRoute(data,session).step,/平台已受理.*微信/)
})
