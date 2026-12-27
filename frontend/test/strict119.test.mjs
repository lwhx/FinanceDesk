import test from 'node:test'
import assert from 'node:assert/strict'
import {reviewQueue,slotId} from '../src/archiveReview.ts'
import {repairRows, finding, rankRepairs, summarize, verifiedTrend} from '../src/recheck.ts'
import {exportIdentity} from '../src/repairTools.ts'

const slot={trade_date:'2026-01-05',report_type:'post_market',version:1}
const good={usable:1,total:1,met:true}
const verdict={met:false,failed:['sector_rankings'],warnings:0,exclusions:0,zero_usable:[],verified:1}
const example=acceptance=>finding({...slot,quality:{
  acceptance,empty_modules:[],warnings:[],counts:{verified:2,not_applicable:1},
  targets:{verified:{...good,total:2},completeness:{...good,total:2}},
  modules:{market_indices:'verified',stock_daily:'verified',sector_rankings:'not_applicable'},
  statistics:{market_indices:good,closes:good,sector_rankings:{usable:0,total:0}},
}},0)

test('an inapplicable required metric remains visible in both action queues',()=>{
  const issue=example(verdict)
  assert.deepEqual(issue.issues,['sector_rankings.target_missed'])
  assert.match(rankRepairs([issue])[0].hint,/板块/)
  const tasks=reviewQueue([slot],new Map([[slotId(slot),verdict]]))
  assert.match(tasks[0].note,/板块未达标/)
  assert.equal(summarize([issue]).affected,1)
  assert.deepEqual(summarize([issue]).verified,{usable:1,total:2})
  assert.deepEqual(verifiedTrend([issue]),[[slot.trade_date,{usable:1,total:2}]])
})
test('missing row evidence or exclusions cannot disappear from the checklist',()=>{
  const gaps={...verdict,failed:[],exclusions:3,inherited_rows:4,evidence_missing:12}
  const issue=example(gaps)
  assert.deepEqual(issue.issues,['template.exclusions','template.evidence'])
  assert.match(rankRepairs([issue])[0].hint,/逐行/)
  const tasks=reviewQueue([slot],new Map([[slotId(slot),gaps]]))
  assert.match(tasks[0].note,/缺 12 项.*4 行.*3 组排除项/)
})
test('inherited fields appear once in the row repair list, even when also excluded',()=>{
  const quality={
    exclusions:[{section:'stock_daily',field:'trade_date',reason:'wrong_day',indices:[1],missing_indices:[1]}],
    preflight:{explicit_evidence:[
      {section:'stock_daily',field:'trade_date',row_numbers:[2,4]},
      {section:'stock_daily',field:'verification_status',row_numbers:[4]},
    ]}
  }
  const rows=repairRows(quality)
  assert.deepEqual(rows.map(r=>[r.row,r.issues.length]),[[2,1],[4,2]])
  assert.equal(rows[0].issues[0].reason,'wrong_day')
  assert.equal(rows[1].issues[0].reason,'missing_row_evidence')
})
test('rejected revision preview identifies its base without fabricating a stored version',()=>{
  const data=exportIdentity({...slot,version:null,base_version:1,preview:true})
  assert.equal(data.version,null)
  assert.equal(data.preview,true)
  assert.equal(data.base_version,1)
  assert.equal(data.projected_version,2)
  assert.match(data.report,/from-v1-preview/)
})
