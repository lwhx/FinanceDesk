import types from '../src/publicationTypes.json' with { type:'json' }
import { publicationFields, validPublicationSchema } from '../src/mcpScopes.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { compareGrant } from '../src/mcpScopes.ts'

const tool = (name,...scopes)=>({name,scopes,parameters:[]})
const catalog = [
  tool('publish_daily_report','reports.write'),
  tool('get_daily_report','reports.read'),
  tool('get_market_backfill_plan','market.read','research.read'),
  tool('sync_price_history','market.sync'),
  tool('sync_trading_calendar','market.sync'),
  tool('sync_portfolio','portfolio.read','portfolio.sync'),
]

test('仅投递授权逐项匹配，复合权限全部满足才计入，补行情只列所需权限',()=>{
  const actual = compareGrant(catalog,['reports.write','offline_access'])
  assert.deepEqual(actual.matched,['publish_daily_report'])
  assert.deepEqual(actual.gaps,[
    {missing:['reports.read'],tools:['get_daily_report']},
    {missing:['market.read','research.read'],tools:['get_market_backfill_plan']},
    {missing:['market.sync'],tools:['sync_price_history','sync_trading_calendar']},
    {missing:['portfolio.read','portfolio.sync'],tools:['sync_portfolio']},
  ])
})

test('每项授权独立核对，只列缺项，不改变原授权或目录',()=>{
  const scopes = Object.freeze(['market.read','portfolio.read'])
  const a = compareGrant(catalog,scopes)
  assert.deepEqual(a.matched,[])
  assert.deepEqual(a.gaps.find(g=>g.tools.includes('sync_portfolio')).missing,['portfolio.sync'])
  assert.deepEqual(a.gaps.find(g=>g.tools.includes('get_market_backfill_plan')).missing,['research.read'])
  const b = compareGrant(catalog,['research.read','market.sync'])
  assert.deepEqual(b.matched,['sync_price_history','sync_trading_calendar'])
  assert.deepEqual(b.gaps.find(g=>g.tools.includes('get_market_backfill_plan')).missing,['market.read'])
  assert.deepEqual(compareGrant(catalog,catalog.flatMap(t=>t.scopes)).gaps,[])
})

test('缺少实际授权或目录时不推断默认匹配数',()=>{
  for(const scopes of [undefined,[]]) assert.equal(compareGrant(catalog,scopes),undefined)
  assert.equal(compareGrant([],['reports.write']),undefined)
  assert.equal(compareGrant([tool('unknown')],['reports.write']),undefined)
})

import { compareParameters, catalogIssues } from '../src/mcpScopes.ts'
import tools from '../src/mcpContract.json' with { type:'json' }
test('客户端参数只在本地按名字对比，忽略次序和重复，不接收凭据或报告正文',()=>{
  assert.equal(compareParameters([],''),undefined)
  assert.deepEqual(compareParameters(['report','dry_run'],'report、report，foo'),{invalid:false,missing:['dry_run'],extra:['foo']})
  assert.deepEqual(compareParameters(['report','dry_run'],'dry_run, report'),{invalid:false,missing:[],extra:[]})
  assert.deepEqual(compareParameters([], '{"report":{}}'),{invalid:true})
  assert.deepEqual(catalogIssues(tools.toReversed().map(t=>({...t,parameters:t.parameters.toReversed()}))),[])
})

import { comparePublication } from '../src/mcpScopes.ts'
test('比较嵌套字段、布尔标记和时段，不把未提供或非法输入判为兼容',()=>{
  const schema={fields:publicationFields,types,
    report_types:['daily_market','pre_market','intraday','post_market'],test_flag:true}
  assert.equal(comparePublication(undefined,'',''),undefined)
  const legacy=comparePublication(schema,'report_type、trade_date, generated_at','daily_market')
  assert.deepEqual(legacy.nested.missing,publicationFields.filter(k=>!['report_type','trade_date','generated_at'].includes(k)))
  assert.equal(legacy.missingFlag,true)
  assert.equal(legacy.legacyOnly,true)
  assert.equal(comparePublication(schema,'','').sessions,undefined)
  assert.equal(comparePublication(schema,'{"report":{}}','').nested.invalid,true)
  const modern=comparePublication(schema,schema.fields.join(','),schema.report_types.join(' '))
  assert.equal(modern.missingFlag,false)
  assert.equal(modern.legacyOnly,false)
  assert.deepEqual(modern.sessions.missing,[])
})

test('MCP requires all report fields, nested source and quality types and exact flags',()=>{
  const valid={types,fields:publicationFields,report_types:['daily_market','post_market','intraday','pre_market'],test_flag:true}
  assert.equal(publicationFields.length,24)
  assert.equal(validPublicationSchema(valid),true)
  for(const field of publicationFields)assert.equal(validPublicationSchema({...valid,fields:publicationFields.filter(k=>k!==field)}),false)
  for(const name of Object.keys(types))assert.equal(validPublicationSchema({...valid,types:{...types,[name]:'bad'}}),false)
  for(const diff of [{types:null},{types:[]},{fields:[]},{test_flag:false},{report_types:['daily_market']},
    {fields:['report_type','trade_date','generated_at','base_version','is_test']},
    {types:{...types,'report.data_sources[].id':'string'}},{types:{...types,dry_run:'string'}}])
    assert.equal(validPublicationSchema({...valid,...diff}),false)
})

test('旧客户端与不可信结构按原始 JSON 检查，不回显内容或跟随远程引用',async()=>{
  const {diagnoseSchema}=await import('../src/clientSchema.ts')
  const legacy={properties:{report:{type:'object',properties:{report_type:{type:'string',enum:['daily_market']}}}}}
  const errors=diagnoseSchema(JSON.stringify(legacy)).join(' ')
  for(const key of ['旧版','dry_run','report.is_test','时段不完整'])assert.ok(errors.includes(key))
  for(const bad of ['{}','{','{"properties":{"report":{"$ref":"https://example.invalid/private"}}}']){
    const notes=diagnoseSchema(bad).join(' ')
    assert.match(notes,/无法解析/)
    assert.doesNotMatch(notes,/private/)
  }
})
