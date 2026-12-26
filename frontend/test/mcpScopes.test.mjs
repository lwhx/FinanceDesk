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
