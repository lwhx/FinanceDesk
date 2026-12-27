import test from 'node:test'
import assert from 'node:assert/strict'
import schema from '../src/publishSchema.json' with {type:'json'}
import {diagnoseSchema} from '../src/clientSchema.ts'
import {deliveryMode,setDelivery,automaticTrend} from '../src/publications.ts'
import {verifiedTrend,repairRows} from '../src/recheck.ts'
import {explicitSessions} from '../src/marketRepair.ts'

test('nested MCP defaults, constants, alternatives, enum and required keys are binding',()=>{
  const errors=x=>diagnoseSchema(JSON.stringify(x))
  assert.deepEqual(errors({inputSchema:schema}),[])
  const other=structuredClone(schema)
  other.$defs.Source.properties.status.enum.reverse()
  other.$defs.Source.required.reverse()
  other.properties.dry_run.title='test'
  assert.deepEqual(errors(other),[])
  for(const change of [
    s=>s.properties.dry_run.default=true,
    s=>s.$defs.DailyReport.properties.timezone.const='UTC',
    s=>s.$defs.DailyReport.properties.schema_version.const='2',
    s=>s.$defs.DailyReport.properties.base_version.anyOf[0].minimum=2,
    s=>s.$defs.Source.properties.status.enum.shift(),
    s=>s.required.push('private_field'),
    s=>s.$defs.Quality.additionalProperties=true,
  ]) {
    const changed=structuredClone(schema)
    change(changed)
    const result=errors(changed).join(' ')
    assert.match(result,/约束/)
    assert.doesNotMatch(result,/private_field/)
  }
})

test('delivery changes one slot and never subscribes to an unavailable channel',()=>{
  const d={plans:{pre_market:{enabled:true,start_date:null},post_market:{enabled:true,start_date:null}},
    monitor_sessions:['post_market','pre_market'],alert_sessions:['pre_market'],report_sessions:['pre_market']}
  setDelivery(d,'pre_market','chat','2026-01-05',false)
  assert.equal(deliveryMode(d,'pre_market'),'chat')
  assert.equal(deliveryMode(d,'post_market'),'archive')
  setDelivery(d,'pre_market','notify','2026-01-05',false)
  assert.equal(deliveryMode(d,'pre_market'),'chat')
  setDelivery(d,'pre_market','notify','2026-01-05',true)
  assert.equal(deliveryMode(d,'pre_market'),'notify')
  assert.equal(d.plans.pre_market.start_date,'2026-01-05')
  assert.deepEqual(d.report_sessions,['pre_market'])
  setDelivery(d,'pre_market','archive','2026-01-06',true)
  assert.deepEqual(d.report_sessions,[])
  assert.equal(d.plans.pre_market.start_date,'2026-01-05')
})

test('automatic archive rate excludes unknown dates, outside plans and unconfirmed gaps',()=>{
  const r={trade_date:'2026-01-05',in_plan:true,calendar:'open',overdue:true,version:null}
  const auto={...r,version:1,overdue:false,submission:{automated_archive:true}}
  assert.deepEqual(automaticTrend([r,auto,{...r,gap_kind:'unconfirmed'},{...auto,submission:null},
    {...auto,in_plan:false},{...r,overdue:false},{...r,calendar:'unknown'}]),
    [[r.trade_date,{total:3,success:1,manual:1}]])
})

test('repair checklist is one based, groups by section and does not change exclusions',()=>{
  const issue={section:'stock_daily',field:'source_ids',reason:'unverified_source',indices:[0,2],missing_indices:[2]}
  const q={exclusions:[issue,{...issue,indices:[0],field:'trade_date'},{...issue,section:'portfolio_snapshot'}]}
  const rows=repairRows(q).filter(r=>r.section==='stock_daily')
  assert.deepEqual(rows.map(r=>[r.row,r.issues.length,r.issues[0].missing]),[[1,2,false],[3,1,true]])
  assert.deepEqual(issue.indices,[0,2])
})
test('verified trend is weighted by applicable modules and excludes unreadable reports',()=>{
  const trade_date='2026-01-05'
  assert.deepEqual(verifiedTrend([{trade_date,quality:null},
    {trade_date,quality:{modules:{a:1,b:1},counts:{verified:1,not_applicable:1}}},
    {trade_date,quality:{modules:{a:1,b:1,c:1},counts:{verified:1}}}]),[[trade_date,{usable:2,total:4}]])
})
test('year boundary import does not infer omitted or blank days',()=>{
  assert.throws(()=>explicitSessions('2027-01-01,'))
  assert.deepEqual(explicitSessions('2026-12-31,开市\n2027-01-02,休市').map(x=>x.is_open),[true,false])
})
