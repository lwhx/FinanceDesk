import {test} from 'node:test'
import assert from 'node:assert/strict'
import {accessReview,protocolHint} from '../src/accessCheck.ts'
import {calendarDraft} from '../src/marketRepair.ts'
import {repairTask} from '../src/recheck.ts'
import {candidates,draftKey} from '../src/repairTools.ts'
import {deliveryPath} from '../src/publications.ts'
import {backupStatus,clientStatus,pushAdvice,deliveryStatus} from '../src/readiness.ts'

const scopes=['reports.write','reports.read']
const tools=scopes.map(s=>({name:s,scopes:[s]}))
const grant={ref:'new',scopes,refresh_expires:230,last_access_expires:201,last_access_scopes:scopes,
  usage:{discovery:{time:170,count:2,scopes,ok:true}}}
test('an actual matching catalog is required even after authorization',()=>{
  assert.equal(accessReview(grant,scopes,tools,200).ready,true)
  for(const diff of [{scopes:scopes.slice(0,1)},{refresh_expires:200},{last_access_expires:199},
      {last_access_scopes:['reports.write']},{usage:{}},{usage:{discovery:{...grant.usage.discovery,count:1}}}]){
    assert.equal(accessReview({...grant,...diff},scopes,tools,200).ready,false)
  }
  const cfg={scope:scopes.join(' '),active:true}
  assert.equal(clientStatus(cfg,{server_time:200,grants:[grant]},tools).ok,true)
  assert.equal(clientStatus(cfg,{server_time:200,grants:[grant,{...grant,scopes:['reports.read']}]},tools).ok,false)
})
test('client diagnostic distinguishes missing fields, execution failures and proof of strict preview',()=>{
  const hint=publication=>protocolHint({publication})
  assert.match(hint({strict:true,ok:true}),/尚无/)
  assert.match(hint({missing:['dry_run','report.is_test']}),/dry_run、report.is_test/)
  assert.match(hint({missing:[],ok:false}),/失败/)
  assert.match(hint({missing:[],strict:true,ok:true,preview:true}),/预检成功/)
})
test('12/24 regression: only sectors are flagged despite good closes and indices',()=>{
  const ok={usable:2,total:2}
  const t=repairTask({issues:[],report_type:'post_market',quality:{modules:{},statistics:{
    sector_rankings:{usable:0,total:12},market_indices:ok,closes:ok}}})
  assert.equal(t.rank,0)
  assert.match(t.hint,/板块 0\/12/)
  assert.doesNotMatch(t.hint,/全部|指数|收盘/)
})
test('candidate ranking respects row references, timestamps and conflicting dates',()=>{
  const day='2026-01-05'
  const src={id:'one',data_date:day,status:'verified',tool:'prices',acquired_at:day+'T15:01:00+08:00'}
  const sources=[{...src,id:'two',tool:'calendar'},src,{...src,id:'early',acquired_at:day+'T14:55:00+08:00'},
    {...src,id:'late',acquired_at:day+'T21:30:00+08:00'},{...src,id:'unverified',status:'partial'}]
  const pick=row=>candidates('stock_daily',{close:12,...row},sources,day,day+'T20:00:00+08:00',true).map(r=>r.id)
  assert.deepEqual(pick({}),['one'])  // calendars cannot substantiate a close
  assert.deepEqual(pick({source_ids:['two']}),[])
  assert.deepEqual(pick({trade_date:'2026-01-04'}),[])
  assert.deepEqual(pick({source_ids:['wrong']}),[])
})
test('batch revision drafts match only the scanned date, slot and version',()=>{
  const scope=[{trade_date:'2026-12-24',report_type:'post_market',version:1}]
  const key=delta=>draftKey(JSON.stringify({trade_date:'2026-12-24',base_version:1,...delta}),scope)
  assert.deepEqual(key({report_type:'daily_market'}),scope[0])
  for(const bad of [{base_version:2},{report_type:'intraday'},{is_test:true},{market_summary:{is_test:true}},
    {trade_date:'2026-12-25'}])assert.throws(()=>key(bad))
})
test('calendar MCP import never infers closure or accepts commit payloads',()=>{
  const session={trade_date:'2027-02-01',is_open:true}
  const data={provider:'fixture',tool:'calendar',acquired_at:'2026-12-26T13:01:23Z',status:'verified',dry_run:true,
    sessions:[session,{trade_date:'2027-02-03',is_open:false}]}
  const parse=obj=>calendarDraft(JSON.stringify(obj),'2027-01-01','2027-12-31',Date.parse('2027-01-01'))
  const result=parse({name:'sync_trading_calendar',arguments:data})
  assert.equal(result.text,'2027-02-01,开市\n2027-02-03,休市')
  assert.equal(result.local,'2026-12-26T21:01:23')
  for(const delta of [{dry_run:false},{confirmation:'x'},{status:'pending'},{acquired_at:'2027-01-02T11:00:00Z'},
      {sessions:[session,session]},{sessions:[{...session,is_open:'0'}]},{sessions:[{...session,trade_date:'2026-02-01'}]}]){
    assert.throws(()=>parse({...data,...delta}))
  }
})
test('a local candidate cannot be counted as a verified restore',()=>{
  const state={local:{count:4,latest:1000},configured:true,verified:true,restored:'2026-12-25',due:false}
  assert.equal(backupStatus(state).ok,true)
  for(const diff of [{failed:true},{last_run:'failed'},{verified:false},{restored:null},{due:true}]){
    assert.equal(backupStatus({...state,...diff}).ok,false)
  }
})
test('delivery configuration distinguishes inferred, archive, subscription and missing external task',()=>{
  const id='post_market'
  const d={plans:{[id]:{enabled:true}},plans_revision:'initial',today:'2026-12-25',
    rows:[{report_type:id,monitor_enabled:true}],report_sessions:[],diagnostics:{[id]:{}},worker_running:true,serverchan_state:'configured'}
  assert.match(deliveryPath(d,id).mode,/待确认/)
  assert.match(deliveryStatus(d).note,/未见 MCP/)
  d.diagnostics[id].mcp={trade_date:d.today}
  assert.equal(deliveryPath(d,id).mode,'仅归档')
  d.report_sessions=[id]
  assert.equal(deliveryPath(d,id).mode,'归档并订阅微信')
  d.rows.push({report_type:id,trade_date:'2026-12-25',version:2,delivery:{status:'failed'}},
    {report_type:id,trade_date:'2026-12-22',version:1,delivery:{status:'accepted'}})
  assert.match(deliveryPath(d,id).last,/12-25 V2 · 发送失败/)
  const form={enabled:true,report_sessions:[id],report_updates:false,daily_limit:5}
  assert.match(pushAdvice(id,form,true,2,0),/首版/)
  assert.match(pushAdvice(id,form,true,1,5),/用完/)
  assert.match(pushAdvice(id,form,true,1,1),/1 次/)
})
