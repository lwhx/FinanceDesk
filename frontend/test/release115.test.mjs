import test from 'node:test'
import assert from 'node:assert/strict'
import {businessRows,reconcile,incidentTimeline} from '../src/business.ts'
import {handshake} from '../src/clientSchema.ts'
import {combineCalendar,monthCoverage,gapBatches} from '../src/marketRepair.ts'
import {candidateGroups,candidates} from '../src/repairTools.ts'
import {accessReview} from '../src/accessCheck.ts'

test('OAuth requires actual discovery by an unexpired matching authorization',()=>{
  const scopes=['reports.write']
  const grant={scopes,last_access_scopes:scopes,last_access_expires:200,refresh_expires:300,
    usage:{discovery:{scopes,ok:true,count:1}}}
  const check=(g,now=100)=>accessReview(g,scopes,[{name:'publish_daily_report',scopes}],now).ready
  assert.equal(check(grant),true)
  assert.equal(check(grant,200),false)
  assert.equal(check({...grant,usage:{}}),false)
  assert.equal(check({...grant,usage:{discovery:{scopes,ok:true,count:0}}}),false)
})
test('MCP handshake distinguishes version drift from a cached schema and never echoes raw input',()=>{
  const source=JSON.stringify({result:{protocolVersion:'2025-03-26',serverInfo:{version:'1.1.15'}}})
  assert.match(handshake(source,'1.1.15'),/仍需核对/)
  assert.match(handshake(source,'1.1.14'),/不同/)
  assert.doesNotMatch(handshake('private','1.1.15'),/private/)
})
test('unique source batches skip conflicting dates, ambiguous tools and multiple original references',()=>{
  const day='2026-12-25',at=day+'T17:00:00+08:00'
  const sources=['a','b'].map(id=>({id,tool:'index',acquired_at:at,status:'verified',data_date:day}))
  const rows=[{},{source_ids:['a']},{source_ids:['a','b']},{source_ids:['a'],trade_date:'2026-12-24'},
    {source_ids:['a'],trade_date:day,verification_status:'verified'},{source_ids:['b']}]
  const result=candidateGroups(rows,r=>candidates('market_indices',r,sources,day,at,true))
  assert.deepEqual(result,[{id:'a',lines:[2]},{id:'b',lines:[6]}])
})
test('2027 calendar deduplicates same-source files, fails closed on disagreement and retains unknown days',()=>{
  const first='2027-01-01,休市'
  assert.equal(combineCalendar([first,first+'\n2027-01-04,1']),first+'\n2027-01-04,开市')
  assert.throws(()=>combineCalendar([first,'2027-01-01,开市']),/冲突/)
  assert.throws(()=>combineCalendar(['2027-02-29,0']))
  const coverage=monthCoverage({start_date:'2027-01-01',end_date:'2027-12-31',missing:['2027-01-01','2027-02-01']},
    [{trade_date:'2027-01-01'},{trade_date:'2027-01-02'}])
  assert.equal(coverage.length,12)
  assert.equal(coverage.reduce((n,m)=>n+m.days,0),365)
  assert.deepEqual(coverage[0],{month:'2027-01',known:30,days:31,added:1,left:0})
  assert.equal(coverage[1].left,1)
})
test('price batches exclude calendar and unresolved conflict rows',()=>{
  const row={day:'2026-12-24',symbol:'SZ000530',reasons:['ohlc_missing']}
  const batch=gapBatches([row,row,{...row,day:'2026-12-25',reasons:['volume_conflict','close_missing']},
    {day:'2027-01-01',symbol:'',reasons:['calendar_missing']}])
  assert.deepEqual(batch.requests,[{symbol:row.symbol,dates:[row.day]}])
  assert.equal(batch.review.length,1)
  assert.equal(batch.calendar.length,1)
})
test('reconciliation counts actual latest versions, not attempts, old receipts or subscriptions',()=>{
  const id='post_market'
  const row={report_type:id,trade_date:'2026-12-25',version:2,archive_source:'manual',delivery:{status:'failed'},
    delivery_history:[{version:1,status:'accepted'}],submission:{source:'mcp',status:'duplicate'}}
  const data={rows:[row,{...row,trade_date:'2026-12-24',version:1,archive_source:'scheduled',delivery:{status:'accepted'}}],
    serverchan_state:'configured',report_sessions:[id],report_updates:true}
  const view=reconcile(data,id)
  assert.equal(view.accepted,1)
  assert.equal(view.automatic,1)
  assert.match(view.push,/其他版本/)
  assert.equal(businessRows(data).length,3)
  assert.equal(reconcile({...data,report_sessions:[]},id).push,'未订阅')
  assert.equal(reconcile(data,'pre_market').archived,0)
})
test('recovery timeline groups recurrences and keeps different dates and expirations separate',()=>{
  const r={id:1,kind:'report_missing',incident_key:'a',subject:'2026-12-24',state:'resolved',first_seen:1,last_seen:3,finished_at:3}
  const items=incidentTimeline([r,r,{...r,id:2,state:'expired',finished_at:5},{...r,id:3,state:'active',first_seen:6,finished_at:null},
    {...r,id:4,subject:'2026-12-25'}])
  assert.equal(items.length,2)
  assert.equal(items[0].episodes,3)
  assert.equal(items[0].lastRecovery,3)
  assert.equal(items[0].recovered,1)
})

import {reportRoute} from '../src/monitor.ts'
test('ServerChan accepted V1 cannot stand in for unconfirmed V2 on the same trading day',()=>{
  const id='post_market',day='2026-12-25'
  const state={channels:{serverchan:{state:'configured',attempts_today:0,daily_limit:5}},
    report_sessions:[id],notify_enabled:true,worker_running:true,latest_by_session:{[id]:day},
    notifications:[{kind:'report',channel:'serverchan',report_type:id,status:'accepted',trade_date:day,version:1}],
    report_diagnostics:{[id]:{trade_date:day,version:2,status:'unknown'}}}
  assert.match(reportRoute(state,id).step,/无最新/)
  assert.equal(reportRoute(state,id).receipt,undefined)
  state.report_diagnostics[id].status='accepted'
  assert.match(reportRoute(state,id).step,/核对微信/)
})
