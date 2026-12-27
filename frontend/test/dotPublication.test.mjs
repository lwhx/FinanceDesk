import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dotPrompt } from '../src/dotPublication.ts'
import { defaultTargets, validTargets } from '../src/api.ts'

test('manual goals default off, Dot always previews with session-aware safety checks', ()=>{
  const goals = defaultTargets()
  assert.equal(Object.keys(goals).length,5)
  assert.ok(Object.values(goals).every(v=>v===0))
  for(const key of ['min_indices','min_sectors','min_closes']){
    for(const bad of [-1,0.1,true,NaN,Infinity,101,'1'])assert.ok(!validTargets({...goals,[key]:bad}))
  }
  for(const [session,inSession,closing] of [['pre_market',0,0],['intraday',1,0],['post_market',1,1]]){
    const prompt=dotPrompt(session)
    const params=JSON.parse(prompt.split('\n').find(row=>row.startsWith('{')))
    assert.deepEqual(params,{...goals,min_completeness:1,min_verified:1,dry_run:true,require_clean:true,min_indices:inSession,min_sectors:inSession,min_closes:closing})
    assert.ok(prompt.includes('report_type='+session) && prompt.includes('verification_status'))
    assert.ok(prompt.includes('source_ids') && prompt.includes('quality.exclusions'))
  }
})
test('copyable example is synthetic and uses strictly read-only preview flags', ()=>{
  const example=JSON.parse(readFileSync(new URL('../src/dotExample.json',import.meta.url),'utf8'))
  assert.ok(example.report.is_test===true && example.dry_run===true && example.require_clean===true)
  assert.equal(Object.keys(example.report.data_quality).length,15)
})

test('Dot 模板按真实来源核对时点，预检失败不降级，按字段和一基行号报告',()=>{
  for (const session of ['pre_market','intraday','post_market']){
    const prompt=dotPrompt(session)
    for (const phrase of ['不得用正式投递代替预检','不得编造来源编号','核对北京时间的交易日','龙虎榜逐行核对',
      'quality.preflight.zero_usable','quality.preflight.guidance','missing_indices','显示时加 1','禁止放宽目标重试'])
      assert.ok(prompt.includes(phrase))
  }
})
