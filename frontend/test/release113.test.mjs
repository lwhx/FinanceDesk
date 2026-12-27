import {test} from 'node:test'
import assert from 'node:assert/strict'
import {aligned,deadline,recheckAccess} from '../src/accessCheck.ts'
import {diagnoseSchema} from '../src/clientSchema.ts'
import schema from '../src/publishSchema.json' with {type:'json'}
import {occurrences} from '../src/readerSearch.ts'
import {deliveryPath} from '../src/publications.ts'
import {reportRoute} from '../src/monitor.ts'
import {rankRepairs} from '../src/recheck.ts'
import {dotPrompt} from '../src/dotPublication.ts'

test('only a new, unexpired grant with its own matching access and tool use can pass',()=>{
  const scopes=['reports.read','reports.write']
  assert.ok(aligned([...scopes,'offline_access'],scopes))
  assert.ok(!aligned(scopes,['reports.read']))
  const fresh={ref:'fresh',scopes,refresh_expires:400,last_access_expires:120,last_access_scopes:scopes,
    usage:{discovery:{ok:true,scopes}}}
  const check=g=>recheckAccess([{...fresh,ref:'old'},g],['old'],scopes,100)
  assert.match(check(fresh),/^已核实/)
  for(const delta of [{ref:'old'},{refresh_expires:100},{last_access_expires:99},{usage:{}},
    {last_access_scopes:['reports.read']},{usage:{call:{ok:false,scopes}}},{scopes:['reports.write']}]){
    assert.doesNotMatch(check({...fresh,...delta}),/^已核实/)
  }
})
test('credential boundaries follow monitor levels',()=>{
  assert.deepEqual([0,1,7,30,31].map(d=>deadline(d*86400)),['已到期','1 天内到期','7 天内到期','30 天内到期',''])
})
test('client schema recognizes tools/list, function wrappers and missing flags',()=>{
  const name='publish_daily_report'
  const list=s=>JSON.stringify({result:{tools:[{name:'other'},{name,inputSchema:s}]}})
  assert.deepEqual(diagnoseSchema(list(schema)),[])
  assert.deepEqual(diagnoseSchema(JSON.stringify([{type:'function',function:{name,parameters:schema}}])),[])
  const old=structuredClone(schema)
  delete old.properties.dry_run
  assert.match(diagnoseSchema(list(old)).join(),/缺少 .*dry_run/)
  assert.match(diagnoseSchema('{"tools":[]}').join(),/未列出/)
  for(const session of ['pre_market','intraday','post_market'])assert.match(dotPrompt(session),/禁止用正式提交检测连接/)
})
test('repeated literal matches keep UTF-16 offsets and never treat input as regex',()=>{
  assert.deepEqual(occurrences('😀复盘复盘','复盘'),[[2,4],[4,6]])
  assert.deepEqual(occurrences('a.B aXb','A.b'),[[0,3]])
  assert.deepEqual(occurrences('[_]','['),[[0,1]])
  assert.deepEqual(occurrences('abc',''),[])
})
test('repair ordering separates empty samples and unusable rows',()=>{
  const row=(offset,total,usable)=>({offset,trade_date:'2026-01-01',report_type:'intraday',issues:[],
    quality:{modules:{sector_rankings:'not_applicable'},statistics:{market_indices:{total,usable}}}})
  assert.deepEqual(rankRepairs([row(0,0,0),row(1,3,2),row(2,1,0),row(3,1,1)]).map(t=>t.row.offset),[2,1,0])
})
test('planned archival, monitoring and notification delivery are independent',()=>{
  const id='post_market'
  const data={plans:{[id]:{enabled:true}},rows:[{report_type:id,monitor_enabled:true}],report_sessions:[],
    diagnostics:{[id]:{mcp:null}},notifications:[],channels:{serverchan:{state:'configured'}},
    notify_enabled:true,worker_running:true,latest_by_session:{[id]:'2026-01-01'}}
  assert.match(deliveryPath(data,id).next,/外部任务/)
  data.diagnostics[id].mcp={trade_date:'2026-01-01'}
  assert.match(deliveryPath(data,id).next,/订阅/)
  assert.match(reportRoute(data,id).step,/未订阅/)
  data.report_sessions.push(id)
  data.notifications.push({kind:'test',channel:'serverchan',report_type:id,status:'accepted'})
  assert.match(reportRoute(data,id).step,/无最新/)
  data.notifications.push({kind:'report',channel:'serverchan',report_type:id,status:'accepted',trade_date:'2026-01-01'})
  assert.match(reportRoute(data,id).step,/核对微信收件/)
})
