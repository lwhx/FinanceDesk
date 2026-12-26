import { test } from 'node:test'
import assert from 'node:assert/strict'
import { acceptance } from '../src/acceptance.ts'
import { validTargets } from '../src/api.ts'

const web={version:'1.1.6',revision:'a'.repeat(40)}
const server={...web,static:web,acceptance:{schema_expected:'0017_market_tasks',schema_current:true,active_by_kind:{},open_tasks:0}}
const ids=['pre_market','intraday','post_market']
const center={today:'2026-12-31',plans:Object.fromEntries(ids.map(id=>[id,{enabled:false,start_date:null}])),
  rows:ids.map(report_type=>({report_type,calendar:'open',in_plan:false,version:null,overdue:true})),report_sessions:[]}
const catalog={...web,tools:[{name:'publish_daily_report',parameters:['dry_run','require_clean','min_completeness','min_verified']},
  ...['sync_trading_calendar','get_market_backfill_plan','sync_price_history'].map(name=>({name}))]}
const review={items:[]}

test('local acceptance separates operational reminders from endpoint success',()=>{
  const ok=acceptance(web,server,{center,catalog,review})
  assert.equal(ok.checks.length,5)
  assert.ok(ok.checks.every(c=>c.ok))
  assert.deepEqual(ok.todo,[])
  const d=acceptance(web,{...server,acceptance:{...server.acceptance,active_by_kind:{oauth_refresh:105},open_tasks:1}},
    {catalog,review,center:{...center,rows:[{...center.rows[0],in_plan:true},...center.rows.slice(1)],
      future_missing:['2027-01-01'],year_boundary:{missing:['2027-01-01','2027-01-02']}}})
  assert.match(d.todo.find(t=>t.action==='monitor').title,/105/)
  assert.match(d.todo.find(t=>t.action==='calendar').title,/2 天/)
  assert.equal(d.todo.find(t=>t.action==='calendar').year,2027)
  assert.match(d.todo.find(t=>t.action==='publications').title,/缺报 1 份/)
  assert.equal(d.todo.filter(t=>t.action==='governance').length,1)
})

test('missing responses, old MCP and unreadable latest cannot pass acceptance',()=>{
  assert.ok(acceptance(web,null,{}).checks.every(c=>!c.ok))
  const r=acceptance(web,server,{center:{...center,rows:[]},review:{items:[{quality:null}]},
    catalog:{...catalog,version:'1.1.5'}})
  assert.equal(r.checks.filter(c=>!c.ok).length,3)
})
test('publication percentages require integers within range',()=>{
  assert.ok(validTargets({min_verified:0,min_completeness:100}))
  for(const n of [NaN,-1,0.3,101,Infinity])assert.ok(!validTargets({min_verified:n,min_completeness:0}))
})
