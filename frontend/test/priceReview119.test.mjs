import test from "node:test"
import assert from "node:assert/strict"
import {sourceFits} from "../src/repairTools.ts"
import {groupFields} from "../src/archiveFields.ts"
import {qualityFieldLabel} from "../src/sections.ts"
import {reviewVersion, sourceLabel, supplementReason} from "../src/marketRepair.ts"

test('stock and fund candidates reject non-quote feeds, keep the board for its own section',()=>{
  for(const tool of ["get_a_share_dragon_tiger_list","get_a_share_margin_trading","get_fund_asset_allocation",
                     "get-fund-asset-composition","get_a_share_lhb","融资融券"]){
    for(const row of [{market:"SZ",code:"000823"},{market:"SH",code:"588710"}])
      assert.equal(sourceFits("stock_daily",row,{tool}),false)
  }
  assert.equal(sourceFits("dragon_tiger_list",{},{tool:"get_news"}),false)
  assert.equal(sourceFits("dragon_tiger_list",{},{tool:"get_a_share_dragon_tiger_list"}),true)
})

test('grouped display keeps original aliases and exposes disagreements',()=>{
  const row={close:17.42,close_price:"17.4200"}
  assert.deepEqual([...groupFields(row,'stock_daily').values()],
    [{key:"close",fields:["close","close_price"],conflict:false,incomplete:false}])
  assert.equal(groupFields({...row,close_price:"17.43"},"portfolio_snapshot").get("close").conflict,true)
  assert.equal(row.close_price,"17.4200")
  assert.equal(qualityFieldLabel("verification_status"),"核验状态")
  assert.equal(qualityFieldLabel("source_ids"),"来源编号")
})

test('quote review preserves version, source and one-based row identity for revisions',()=>{
  const a={section:'stock_daily',version:7,row_index:3,source_ids:['ss']}
  const b={section:'portfolio_snapshot',version:7,row_index:0,source_ids:['pt']}
  assert.equal(reviewVersion([{source:{}},{source:a},{source:b}]),7)
  assert.equal(reviewVersion([{source:{}}]),undefined)
  assert.match(sourceLabel(a),/个股行情 V7 · 第 4 行 · ss/)
  assert.match(sourceLabel(b),/持仓快照 V7 · 第 1 行 · pt/)
  assert.match(supplementReason('incompatible_source'),/来源用途/)
})
