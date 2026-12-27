import test from 'node:test'
import assert from 'node:assert/strict'
import {alertAudit} from '../src/archiveReview.ts'
import {businessRows} from '../src/business.ts'
import {capability,expectation,proposal} from '../src/deliveryAudit.ts'
import {automaticTrend,wizardDraft} from '../src/publications.ts'
import {deliveryStatus,backupStatus} from '../src/readiness.ts'
import {calendarFocus,credible} from '../src/calendarAudit.ts'

const id='post_market', day='2026-12-25'
function sample(){
  const plans={pre_market:{enabled:false},intraday:{enabled:false},post_market:{enabled:true,start_date:'2026-12-24'}}
  return {today:day,plans,plans_revision:'saved',rows:[{
    in_plan:true,trade_date:day,report_type:id,monitor_enabled:true,calendar:'open',
    archive_source:'manual',submission:{automated_archive:true},version:2,delivery:{status:'unknown'}
  }],diagnostics:{post_market:{mcp:{first_day:'2026-12-24'}}},report_sessions:[id],
  worker_running:true,serverchan_state:'configured',attempts_today:1,daily_limit:5}
}
test('after V1 MCP then V2 manual, a successful slot remains automatic but its latest version is manual',()=>{
  const data=sample(),audit=alertAudit(data)[2]
  assert.equal(audit.automatic,1)
  assert.equal(audit.latest,0)
  assert.doesNotMatch(audit.advice,/无自动入库/)
  assert.equal(automaticTrend(data.rows)[0][1].success,1)
  assert.equal(businessRows(data)[2].ever,1)
  assert.equal(businessRows(data)[2].automatic,0)
  assert.equal(deliveryStatus(data).ok,true)
  data.rows[0].submission={automated_archive:false}
  assert.equal(alertAudit(data)[2].automatic,0)
  assert.equal(deliveryStatus(data).ok,false)
})
test('chat, unknown, first archive, future dates and plans remain distinguishable',()=>{
  const d=sample()
  assert.match(expectation(d,'intraday').label,/仅聊天/)
  d.plans.post_market.start_date='2027-01-01'
  assert.equal(expectation(d,id).required,false)
  d.plans_revision='initial'
  d.plans.post_market.start_date=null
  d.plans.intraday.enabled=true
  const draft=wizardDraft(d)
  proposal(d,draft,day)
  assert.equal(draft.plans.intraday.start_date,day)
  assert.equal(draft.plans.post_market.start_date,'2026-12-24')
  assert.equal(d.plans.post_market.start_date,null)
  assert.equal(expectation(d,id).start,'2026-12-24')
  assert.equal(expectation(d,'intraday').required,false)
})
test('readiness matches the target session, live quota, worker, and fresh delivery',()=>{
  const d=sample()
  for (const diff of [{report_sessions:['intraday']},{attempts_today:5},{worker_running:false},
      {daily_limit:undefined},{serverchan_state:'invalid'}]){
    assert.equal(deliveryStatus({...d,...diff}).ok,false)
  }
  const state={subscriptions:[id],state:'configured',worker:true,limit:5,used:5}
  assert.equal(capability(state,id).left,0)
  assert.match(capability(state,id).label,/已用完/)
  assert.match(capability({...state,used:1},id).label,/仅首版/)
  assert.match(capability(state,'intraday').label,/未订阅/)
})
test('calendar year follows the earliest gap and a SQLite sidecar blocks local acceptance',()=>{
  assert.equal(calendarFocus({today:'2029-12-18',future_missing:[],year_boundary:{missing:['2030-01-01']}}),2030)
  assert.equal(calendarFocus({today:'2031-01-01',future_missing:[]}),2031)
  assert.equal(credible(' N/A '),false)
  const state=backupStatus({policy:{mode:'local'},local:{snapshot:'a',count:1,blocked:'snapshot_in_use'},
    local_history:[{verified:true,snapshot:'a'}]})
  assert.equal(state.ok,false)
  assert.match(state.drill,/日志/)
})
