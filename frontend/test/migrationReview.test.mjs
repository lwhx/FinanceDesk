import { test } from 'node:test'
import assert from 'node:assert/strict'
import { canReview, reviewKey, reviewProgress } from '../src/migrationReview.ts'

const plan = { trade_date:'2026-12-23', versions:[2,3], confirmation:'plan', retained:[1], target_exists:false }
const second = { trade_date:plan.trade_date, version:2, markers:['market_summary.is_test'], original:'{}', review:'a'.repeat(64) }

test('迁移核对仅限当前待迁移、原文和测试标记齐全的版本', () => {
  assert.equal(canReview(plan,second),true)
  assert.equal(canReview(plan,{...second, markers:['is_test']}),true)
  for(const difference of [{trade_date:'2026-12-24'}, {version:1}, {markers:[]}, {markers:['summary.is_test']}, {original:''}, {review:undefined}]) {
    assert.equal(canReview(plan,{...second,...difference}),false)
  }
  assert.equal(canReview({...plan,target_exists:true},second),false)
})

test('按预览顺序提交逐版核对凭证，未核对、计划变化及目标冲突时禁止迁移', () => {
  const checked = new Map()
  const third = 'b'.repeat(64)
  checked.set(reviewKey(plan,3),third)
  assert.deepEqual(reviewProgress(plan,checked),{ reviews:[third], missing:[2], ready:false })
  checked.set(reviewKey(plan,2),second.review)
  assert.deepEqual(reviewProgress(plan,checked),{ reviews:[second.review, third], missing:[], ready:true })
  assert.equal(reviewProgress({...plan,target_exists:true},checked).ready,false)
  assert.deepEqual(reviewProgress({...plan,confirmation:'updated'},checked).missing,[2,3])
  checked.delete(reviewKey(plan,3))
  assert.equal(reviewProgress(plan,checked).ready,false)
})
