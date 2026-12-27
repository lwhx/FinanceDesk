import { test } from 'node:test'
import assert from 'node:assert/strict'
import {scopeDiff,expiryHint} from '../src/mcpScopes.ts'
import {holdingSymbols} from '../src/marketRepair.ts'
import {changedFields} from '../src/versionChanges.ts'

test('business scopes ignore renewal metadata, expiry respects explicit offsets',()=>{
  assert.deepEqual(scopeDiff(['offline_access','reports.read'],['market.sync']),{added:['market.sync'],removed:['reports.read']})
  const end='2026-01-02T08:00:00+08:00'
  assert.equal(expiryHint(end,Date.parse('2026-01-01T00:00:00Z')),'剩余 1 天')
  assert.equal(expiryHint(end,Date.parse('2026-01-02T00:00:00Z')),'已过期')
  assert.equal(expiryHint(null),'永不过期')
})
test('holdings cannot coerce invalid quantities',()=>{
  for(const quantity of [true,null,1.1,[1],{},Infinity,'1e4','1.5',-1])
    assert.deepEqual(holdingSymbols([{market:'SZ',code:'000823',quantity}]),[])
})
test('revision differences preserve exact numbers, ignore key order and withhold values',()=>{
  const older={data_quality:{news:{status:'pending'}},news:[{text:'private',a:9007199254740993n}],data_sources:[]}
  const current={...older,news:[{a:9007199254740992n,text:'private'}]}
  assert.deepEqual(changedFields(older,current),[{section:'news',fields:['a']}])
  assert.deepEqual(changedFields(older,older),[])
})
