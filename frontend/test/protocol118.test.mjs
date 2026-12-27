import {test} from 'node:test'
import assert from 'node:assert/strict'
import {permissionRows,nextAccessStep,protocolHint} from '../src/accessCheck.ts'
import {dotPrompt,checkReceipt,checkArchive} from '../src/dotPublication.ts'

test('OAuth compares saved, granted and effective scopes separately',()=>{
  const goal=['reports.write','reports.read']
  const g={scopes:['reports.write','market.read'],last_access_scopes:['market.read'],refresh_expires:200}
  const rows=permissionRows(g,goal)
  assert.equal(rows.length,8)
  const row=code=>rows.find(r=>r.code===code)
  assert.equal(row('reports.write').used,false)
  assert.match(row('reports.read').action,/重新授权/)
  assert.match(row('market.read').action,/旧授权/)
  assert.match(nextAccessStep(g,goal,[],100),/重新连接/)
  assert.match(nextAccessStep({...g,scopes:goal},goal,[],100),/续期/)
  assert.match(nextAccessStep({...g,scopes:goal,last_access_expires:120},goal,[],100),/申请范围/)
  assert.match(protocolHint({publication:{ok:true,missing:[],receipt:'test'}}),/测试稿/)
  assert.match(protocolHint({publication:{ok:true,missing:[],receipt:'duplicate'}}),/未新增/)
})

test('real delivery needs matching formal receipt, archive origin, date, session and version',()=>{
  const day='2026-01-05',session='post_market'
  const receipt={trade_date:day,report_type:session,version:1,success:true,dry_run:false,is_test:false,status:'created'}
  const check=patch=>checkReceipt(JSON.stringify({...receipt,...patch}),day,session)
  assert.equal(check({}).version,1)
  assert.equal(check({status:'updated',version:2}).version,2)
  for(const bad of [{version:2},{is_test:true},{dry_run:true},{status:'duplicate'},{report_type:'pre_market'},
      {trade_date:'2026-01-06'},{success:false},{is_test:undefined},{version:true},{payload:'private'}])
    assert.ok(check(bad).error)
  const verify=patch=>checkArchive([{...receipt,archive_source:'mcp',calendar:'open',...patch}],day,session,1)
  assert.match(verify({}),/与回执的日期/)
  for(const bad of [{migration_pending:true},{version:2},{archive_source:'manual'},{calendar:'unknown'},{version:null}])
    assert.doesNotMatch(verify(bad),/与回执的日期/)
  for(const s of ['pre_market','intraday','post_market']){
    const t=dotPrompt(s)
    for(const word of ['source_ids','explicit_evidence','latest_version','dry_run=false','duplicate','is_test=false','七个字段'])
      assert.ok(t.includes(word))
  }
})
