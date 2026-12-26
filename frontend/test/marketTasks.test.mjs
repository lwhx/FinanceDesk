import test from 'node:test'
import assert from 'node:assert/strict'
import { repairTask,taskScope,taskIssues,taskStep } from '../src/marketRepair.ts'

const today='2026-12-26'
const scope=taskScope('sh588710，sz000823\nBJ920001','2026-12-01','2026-12-25',today)
const makeSymbol = symbol=>({...symbol,sessions:5,complete:5,close_missing:[],ohlc_missing:[],price_conflict:[],volume_conflict:[]})
const complete={...scope,id:42,archived:false,created_at:'2026-12-26T01:00:00Z',
  symbols:scope.symbols.map(makeSymbol),calendar_missing:[],total:15,complete:15,quotes_needed:0,conflicts:0,next_step:'complete',waiting:false}

test('补全任务解析多市场证券并保留前导零，不猜测市场或删除重复项',()=>{
  assert.deepEqual(scope.symbols,[{market:'SH',code:'588710'},{market:'SZ',code:'000823'},{market:'BJ',code:'920001'}])
  for(const text of ['', 'SH12345', 'SZ000823 sz000823','000823','HK123456','SH1234567','SH123456@']){
    assert.throws(()=>taskScope(text,today,today,today))
  }
  const list=Array.from({length:20},(_,i)=>'SH'+String(600000+i)).join(' ')
  assert.equal(taskScope(list,today,today,today).symbols.length,20)
  assert.throws(()=>taskScope(list+' BJ920001',today,today,today))
})

test('补全范围按自然日含首尾验证，允许闰年 366 天，拒绝无效、未来和倒序日期',()=>{
  const check=(from,to)=>taskScope('SZ000823',from,to,today)
  assert.doesNotThrow(()=>check('2024-01-01','2024-12-31'))
  assert.doesNotThrow(()=>check(today,today))
  for(const [from,to] of [['2024-01-01','2025-01-01'],['2025-02-29','2025-03-01'],[today,'2026-12-27'],
    ['1989-12-31','1990-01-01'],[today,'2026-12-25'],['',today]])assert.throws(()=>check(from,to))
})

test('未知日历、未收盘、无开市以及有成交量冲突时均不报完成',()=>{
  assert.equal(taskStep(complete),'补全完成')
  assert.match(taskStep({...complete,calendar_missing:['2026-12-23'],quotes_needed:3}),/日历/)
  assert.match(taskStep({...complete,waiting:true,total:0,complete:0}),/等待今日收盘/)
  assert.match(taskStep({...complete,waiting:true}),/等待今日收盘/)
  assert.match(taskStep({...complete,total:0,complete:0}),/无开市日/)
  assert.match(taskStep({...complete,conflicts:1}),/复核量价/)
  assert.match(taskStep({...complete,quotes_needed:1}),/日线/)
  assert.notEqual(taskStep({...complete,complete:14}),'补全完成')
  assert.notEqual(taskStep({...complete,next_step:'unknown'}),'补全完成')
})

test('同日同证券的量价冲突合并，保留独立价格缺口和统一日历缺口',()=>{
  const a='2026-12-02', b='2026-12-03', c='2026-12-04'
  const data={...complete,calendar_missing:[a],symbols:[
    {...complete.symbols[1],price_conflict:[b],volume_conflict:[b,c],ohlc_missing:[c]},
    {...complete.symbols[0],close_missing:[b]},
  ]}
  assert.deepEqual(taskIssues(data),[
    {day:a,symbol:'',reasons:['calendar_missing']},
    {day:b,symbol:'SH588710',reasons:['close_missing']},
    {day:b,symbol:'SZ000823',reasons:['price_conflict','volume_conflict']},
    {day:c,symbol:'SZ000823',reasons:['ohlc_missing','volume_conflict']},
  ])
})

test('多证券指引只传日期与代码，不携带内部任务字段及进度，写入须先确认',()=>{
  const prompt=repairTask(complete)
  assert.deepEqual(JSON.parse(prompt.split('\n')[0].match(/\{.*\}/)[0]),scope)
  for(const key of ['get_market_backfill_plan','sync_trading_calendar','sync_price_history','只预览','等待确认','confirmation'])assert.ok(prompt.includes(key))
  assert.equal(repairTask('SZ','000823',today,today),repairTask(taskScope('SZ000823',today,today,today)))
})
