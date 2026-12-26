import test from 'node:test'
import assert from 'node:assert/strict'
import { exclusionNotice, issueLabel, priceConflict, explicitSessions, repairTask, sourceLabel } from '../src/marketRepair.ts'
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
test('quote provenance explains the row, each cited source and the volume conversion',()=>{
  const label = sourceLabel({section:'stock_daily',version:2,row_index:0,
    contributors:[{id:'ref-1',provider:'A'},{id:'ref-2',provider:'B'}],original_unit:'lots',multiplier:100})
  assert.match(label,/个股行情 V2.*第 1 行.*ref-1.*A.*ref-2.*B.*原单位 手 × 100/)
  for(const id of ['invalid_close_time','invalid_volume','invalid_volume_unit','volume_conflict']) assert.ok(reasonLabels[id])
})

test('latest excluded close explains the reason and identifies an older displayed close',()=>{
  const rejected={trade_date:'2026-01-06',version:2,reasons:['invalid_close_time','invalid_basis']}
  assert.equal(exclusionNotice(null,'2026-01-05'),'')
  const label=exclusionNotice(rejected,'2026-01-05')
  assert.match(label,/2026-01-06.*V2.*未采纳.*生成.*归档.*未复权.*2026-01-05/)
  assert.doesNotMatch(label,/invalid_close_time|invalid_basis/)
  assert.match(exclusionNotice({...rejected,reasons:['price_conflict']}),/冲突.*暂无可用收盘价/)
  assert.doesNotMatch(exclusionNotice({...rejected,reasons:['private_field']}),/private_field|undefined/)
})

test('K 线和补录任务按字段说明冲突，保留无争议收盘价',()=>{
  assert.match(priceConflict(['open','high','volume']),/开盘价、最高价冲突.*保留一致的收盘价/)
  assert.match(exclusionNotice({trade_date:'2026-01-05',version:2,reasons:['price_conflict'],
    conflict_fields:['low','close']}),/最低价、收盘价冲突.*收盘价及 K 线已留空/)
  assert.match(issueLabel({reasons:['price_conflict','volume_conflict'],fields:['high','volume']}),/最高价冲突.*成交量冲突/)
  assert.doesNotMatch(priceConflict(['secret','constructor']),/secret|constructor|undefined/)
  for(const reason of ['invalid_source_time','calendar_closed','calendar_unknown']) assert.ok(reasonLabels[reason])
})

test('单行错误、多条有效报价冲突和部分龙虎榜分别说明',()=>{
  assert.match(reasonLabels.invalid_ohlc,/单行/)
  assert.match(reasonLabels.ohlc_conflict,/多条有效报价.*冲突/)
  assert.match(reasonLabels.partial_list,/龙虎榜.*周月报/)
  assert.match(priceConflict(['high']),/多条有效报价.*最高价冲突.*保留一致的收盘价/)
})

test('从持仓预填只保留有明确市场的唯一代码，不创建任务',async()=>{
  const {holdingSymbols}=await import('../src/marketRepair.ts')
  const stock={market:'SZ',code:'000823',quantity:120}
  assert.deepEqual(holdingSymbols([null,stock,stock,{...stock,market:'SH',code:'588710'},
    {...stock,code:'000001',quantity:0},{...stock,market:'XX'},{...stock,code:823}]),['SZ000823','SH588710'])
})
