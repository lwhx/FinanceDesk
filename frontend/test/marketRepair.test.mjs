import test from 'node:test'
import assert from 'node:assert/strict'
import { explicitSessions, repairTask, sourceLabel } from '../src/marketRepair.ts'
import { reasonLabels } from '../src/qualityHints.ts'

test('calendar paste preserves gaps, validates dates and rejects contradictions',()=>{
  assert.deepEqual(explicitSessions('2026-01-01\t休市\r\n2026-01-05，1'),[
    {trade_date:'2026-01-01',is_open:false},{trade_date:'2026-01-05',is_open:true}])
  for(const input of ['2026-02-29 0','2026-02-03 ?','2026-01-01 开市\n2026-01-01 0','2026-01-05']){
    assert.throws(()=>explicitSessions(input))
  }
})
test('recheck distinguishes provenance, strict checks and confirmation',()=>{
  assert.match(sourceLabel({legacy:true,provider:'A'}),/最后来源.*A/)
  assert.match(sourceLabel({section:'portfolio_snapshot',source_ids:['A'],version:3}),/持仓快照 V3.*A/)
  for(const id of ['invalid_ohlc','incomplete_ohlc','supplement_conflict']) assert.ok(reasonLabels[id])
  const task=repairTask('SZ','000001','2026-01-01','2026-01-05')
  for(const t of ['000001','get_market_backfill_plan','sync_trading_calendar','sync_price_history','等待确认']) assert.ok(task.includes(t))
})
