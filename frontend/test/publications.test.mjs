import {test} from 'node:test'
import assert from 'node:assert/strict'
import {groupDays,hasGap,slotDetail,retryRequest} from '../src/publications.ts'

const gap = {trade_date:'2026-12-25',report_type:'intraday',state:'missing',overdue:true,version:null,calendar:'open'}
const archive = {...gap,state:'archived',version:2,overdue:false,delivery:{id:31,status:'accepted',can_retry:false}}

test('only confirmed open, overdue, unarchived slots are gaps, including tests and rejected submissions',()=>{
  for (const state of ['rejected','test_only']) {
    assert.equal(hasGap({...gap,state}),true)
    assert.equal(slotDetail({...gap,state}),'超期缺报')
  }
  for (const row of [archive,{...gap,calendar:'unknown'},{...gap,calendar:'closed'},{...gap,overdue:false}])
    assert.equal(hasGap(row),false)
})

test('filter keeps the three sessions aligned on a day with gaps and skips archived days',()=>{
  const rows=[{...archive,report_type:'pre_market'},gap,{...archive,report_type:'post_market'},{...archive,trade_date:'2026-12-24'}]
  const days=groupDays(rows,true)
  assert.deepEqual(days.map(d=>d.day),['2026-12-25'])
  assert.deepEqual(days[0].slots.map(s=>s.report_type),['pre_market','intraday','post_market'])
  assert.equal(groupDays(rows,false).length,2)
})

test('an archived version survives later duplicate or rejected requests',()=>{
  assert.equal(slotDetail({...archive,submission:{status:'duplicate'}}),'平台已受理')
  assert.equal(slotDetail({...archive,submission:{status:'conflict'}}),'最近提交已退回')
  assert.equal(slotDetail({...archive,delivery:{status:'unknown'}}),'无推送记录')
})

test('retry request requires server permission, delivery id and exact archived version',()=>{
  assert.equal(retryRequest(archive),null)
  assert.equal(retryRequest({...archive,delivery:{can_retry:true}}),null)
  const delivery={id:17,status:'failed',can_retry:true}
  assert.equal(retryRequest({...gap,delivery}),null)
  assert.deepEqual(retryRequest({...archive,delivery}),{id:17,trade_date:'2026-12-25',report_type:'intraday',version:2})
})
