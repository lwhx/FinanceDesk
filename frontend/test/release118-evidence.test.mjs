import test from 'node:test'
import assert from 'node:assert/strict'
import {candidateGroups,candidates,exportIdentity,groupedRows,selectionIssue,sourceFits} from '../src/repairTools.ts'

const day='2026-12-25', at=day+'T17:00:00+08:00'
const quote={market:'SZ',code:'000823',close:17.42,price_basis:'unadjusted'}
const fund={...quote,market:'SH',code:'588710'}
const source=(tool,id,symbols)=>({tool,id,symbols,status:'verified',acquired_at:at,data_date:day})
const book=source('get_portfolio','book')
const stock=source('get_a_share_prices_snapshot','ss',['SZ000823'])
const etf=source('get_fund_market_snapshot','et',['SH588710'])

test('price evidence rejects unrelated purposes and incompatible defaults',()=>{
  for(const tool of ['get_news','news_notice_detail','get_a_share_financials_balance_sheets','交易所公告',
    'get_fund_holders_top','get_fund_portfolio_holdings','get_fund_performance_nav_snapshot','calendar']){
    for(const row of [quote,fund])assert.equal(sourceFits('stock_daily',row,source(tool,'bad')),false)
  }
  assert.equal(sourceFits('stock_daily',quote,source('legacy_import','old')),true)
  assert.ok(selectionIssue('stock_daily',quote,['ss','nav'],[stock]))
  assert.ok(selectionIssue('portfolio_snapshot',quote,['book'],[book,stock]))
  assert.equal(selectionIssue('portfolio_snapshot',quote,['book','ss'],[book,stock]),'')
  assert.ok(selectionIssue('stock_daily',{...quote,source_ids:['original']},['ss'],[stock]))
})

test('per-row source batches skip ambiguous and unverifiable records',()=>{
  const rows=[quote,fund,{...quote,trade_date:'2026-12-24'},{...fund,code:'588711'}]
  const suggest=row=>candidates('stock_daily',row,[stock,etf,source('get_news','n')],day,at,true)
  assert.deepEqual(groupedRows(candidateGroups(rows,suggest)),[{n:1,id:'ss'},{n:2,id:'et'}])
  assert.deepEqual(candidateGroups(rows,row=>[...suggest(row),...suggest(row)]),[])
})

test('quality exports keep report identity and distinguish test and preview',()=>{
  const id={trade_date:day,report_type:'post_market',version:2}
  assert.equal(exportIdentity(id).report,'2026-12-25-post_market-v2')
  const meta=exportIdentity({...id,is_test:true,preview:true,body:'not exported'})
  assert.equal(meta.report,'2026-12-25-post_market-v2-test-preview')
  assert.equal(meta.version,2)
  assert.equal(meta.trade_date,day)
  assert.equal('body' in meta,false)
})
