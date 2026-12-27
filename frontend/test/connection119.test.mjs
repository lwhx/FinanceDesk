import test from 'node:test'
import assert from 'node:assert/strict'
import {jointReview,nextAccessStep} from '../src/accessCheck.ts'
import {clientStatus} from '../src/readiness.ts'
import {clientUpgrade} from '../src/clientSchema.ts'
import {reviewTaskRules,dotPrompt} from '../src/dotPublication.ts'
import schema from '../src/publishSchema.json' with {type:'json'}

const scopes=['reports.write'],tool='publish_daily_report'
const tools=[{name:tool,scopes}]
const discovery={time:10,scopes,ok:true,count:1}
const preview={time:11,tool,ok:true,scopes,strict:true,thresholds:true,preview:true,missing:[],receipt:'preview'}
const formal={...preview,preview:false,time:12,receipt:'created'}
const grant={ref:'test1',scopes,last_access_scopes:scopes,last_access_expires:25,refresh_expires:50}
const check=(publication,extra={})=>jointReview({...grant,usage:{discovery,preflight:preview,publication,...extra}},scopes,tools,20)

test('permission, catalog, strict preflight and approved formal delivery need separate evidence',()=>{
  const c=check(preview)
  assert.deepEqual(c.stages.map(s=>s.status),['通过','通过','通过','待验证'])
  assert.equal(c.complete,false)
  const warning={protocol_warning:{time:9,count:1,missing:['dry_run']}}
  assert.equal(check(preview,warning).complete,false)
  assert.match(check(preview,warning).detail,/旧协议/)
  const g={...grant,usage:{...warning,discovery,preflight:preview,publication:preview}}
  assert.match(nextAccessStep(g,scopes,tools,20),/等待/)
  const status=clientStatus({scope:scopes.join(' '),active:true},{server_time:20,grants:[g]},tools)
  assert.equal(status.joint,false)
  assert.match(status.note,/旧协议/)
  for(const patch of [{receipt:'duplicate'},{receipt:'test'},{receipt:'failed'},{receipt:'unknown'},
    {receipt:undefined},{scopes:['reports.read']},{ok:false},{tool:'get_report_status'},{time:10},
    {missing:['report.is_test']},{strict:false},{thresholds:false}]){
    assert.equal(check({...formal,...patch}).complete,false)
  }
  assert.equal(check(formal,{preflight:undefined}).complete,false)
  assert.equal(check(formal,{preflight:{...preview,receipt:'failed'}}).complete,false)
  assert.equal(check(formal,{discovery:{...discovery,time:12}}).complete,false)
  assert.equal(check(formal,warning).complete,false)
  for(const receipt of ['created','updated'])assert.equal(check({...formal,receipt}).complete,true)
})

test('read-only grants skip publishing checks without manufacturing a formal receipt',()=>{
  const scopes=['reports.read']
  const view=jointReview({...grant,scopes,last_access_scopes:scopes,usage:{discovery:{...discovery,scopes}}},
    scopes,[{name:'get_report_status',scopes}],20)
  assert.deepEqual(view.stages.map(s=>s.status),['通过','通过','不适用','不适用'])
  assert.equal(view.formal,false)
  assert.equal(view.complete,true)
})

test('client version alone cannot override a report-only or obsolete client contract',()=>{
  const version='1.1.19', init=JSON.stringify({serverInfo:{version},protocolVersion:'2025-11-25'})
  const old=clientUpgrade('report','report_type','daily_market','',version,init)
  assert.ok(old.blocked)
  assert.match(old.notes.join(' '),/仅有 report.*is_test.*daily_market/)
  const legacy=JSON.stringify({properties:{report:{type:'object'}}})
  assert.ok(clientUpgrade('','','',legacy,version,init).blocked)
  assert.ok(clientUpgrade('','','',JSON.stringify(schema),'1.1.18',init).blocked)
  assert.equal(clientUpgrade('','','',JSON.stringify(schema),version,init).blocked,false)
  assert.doesNotMatch(JSON.stringify(clientUpgrade('private','private','','private',version,'')),/private/)
})

test('Dot rule review is local and flags stale fallbacks without echoing operator input',()=>{
  const check=s=>reviewTaskRules(s,'post_market')
  const old='按 FinanceDesk v1.1.2 的逐行规则，若支持 dry_run 可先预检，旧版工具只支持 daily_market 时用 daily_market。private'
  const result=check(old)
  assert.equal(result.state,'review')
  assert.match(result.notes.join(' '),/旧版.*daily_market.*可选预检.*require_clean.*min_closes.*逐行证据/)
  assert.doesNotMatch(JSON.stringify(result),/private/)
  assert.equal(check('仅在当前 ChatGPT 会话交付').state,'chat')
  assert.equal(check('Bearer private').state,'redact')
  assert.equal(check('a'.repeat(32769)).state,'redact')
  assert.equal(check('  '),undefined)
  for(const session of ['pre_market','intraday','post_market']){
    const text=dotPrompt(session)
    assert.match(text,/显式|explicit_evidence/)
    assert.equal(reviewTaskRules(text,session).state,'same')
    assert.equal(reviewTaskRules(text+'\n请注意。',session).state,'custom')
    assert.equal(reviewTaskRules(text.replace('"min_verified":1','"min_verified":0'),session).state,'review')
  }
  assert.equal(check(dotPrompt('pre_market')).state,'review')
})
