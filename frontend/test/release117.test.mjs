import test from 'node:test'
import assert from 'node:assert/strict'
import {repairDestination} from '../src/publications.ts'
import {catalogDiff} from '../src/clientSchema.ts'
import {classifyGaps} from '../src/marketRepair.ts'
import {sourceFits} from '../src/repairTools.ts'
import {jointReview} from '../src/accessCheck.ts'
import {backupStatus} from '../src/readiness.ts'

test('an old cached client cannot pass joint acceptance after an incomplete submission',()=>{
  const name='publish_daily_report', scopes=['reports.write'],tools=[{name,scopes}]
  const result=catalogDiff(JSON.stringify({result:{tools:[{name},{name},{name:'sensitive'}]}}),[name,'get_report'])
  assert.match(result,/1 \/ 2.*2 个.*get_report/)
  assert.doesNotMatch(result,/sensitive/)
  const preview={time:12,tool:name,ok:true,scopes,strict:true,thresholds:true,preview:true,missing:[]}
  const check=(publication,unexpected=0)=>jointReview({scopes,last_access_scopes:scopes,last_access_expires:25,
    refresh_expires:50,usage:{discovery:{time:11,scopes,ok:true,count:1,unexpected},preflight:preview,publication}},scopes,tools,20)
  assert.ok(check(preview).prepared)
  assert.ok(!check(preview).complete)
  assert.ok(!check(preview,1).prepared)
  assert.ok(!check({...preview,time:14,preview:false,missing:['dry_run']}).prepared)
  assert.ok(!check({...preview,time:14,preview:false,missing:['dry_run']}).complete)
})

test('a changed slot takes precedence over a stale backfill link',()=>{
  const row={calendar:'open'}
  assert.equal(repairDestination(row),'backfill')
  for(const [extra,target] of [[{version:1},'revision'],[{schedule:{}},'scheduled'],[{calendar:'unknown'},'calendar'],
    [{calendar:'closed'},'closed'],[{version:2,migration_pending:true},'test']])
    assert.equal(repairDestination({...row,...extra}),target)
})

test('quotes require matching security, basis and tool family',()=>{
  const row={market:'SZ',code:'000823',price_basis:'unadjusted'}
  const ok={tool:'get_a_share_prices',security_type:'stock',symbols:['SZ000823'],price_basis:'unadjusted'}
  assert.ok(sourceFits('stock_daily',row,ok))
  for(const patch of [{tool:'get_fund_market_snapshot'},{tool:'get_fund_nav'},{price_basis:'adjusted'},
    {security_type:'fund'},{symbols:['SH588710']}])assert.ok(!sourceFits('stock_daily',row,{...ok,...patch}))
  const etf={market:'SH',code:'588710'}
  assert.ok(sourceFits('stock_daily',etf,{tool:'fund_market_snapshot'}))
  assert.ok(!sourceFits('stock_daily',etf,{tool:'fund_nav'}))
})

test('suspensions require evidence and cannot suppress conflicts',()=>{
  const item={symbol:'SZ000823',day:'2026-01-05',reasons:['close_missing']}
  const line='SZ000823,2026-01-05,停牌,交易所公告'
  assert.deepEqual(classifyGaps([item],line)[0].reasons,['suspended'])
  assert.deepEqual(item.reasons,['close_missing'])
  assert.throws(()=>classifyGaps([item],line.split('交易所')[0]))
  assert.throws(()=>classifyGaps([{...item,reasons:['conflict']}],line))
})

test('backup policy keeps WebDAV default and binds a local drill to the latest snapshot',()=>{
  const state={local:{snapshot:'x',count:1},local_history:[{verified:true,snapshot:'x'}]}
  assert.ok(!backupStatus(state).ok)
  assert.ok(!backupStatus({...state,policy:{mode:'both'}}).ok)
  state.policy={mode:'local'}
  assert.ok(backupStatus(state).ok)
  state.local.snapshot='changed'
  assert.ok(!backupStatus(state).ok)
})
