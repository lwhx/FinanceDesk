import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reportBody } from '../src/api.ts'

test('预检、导入、修订和预约传输原始 JSON，不把编号与小数转成 JS 数值再序列化',()=>{
  const raw=' { "id":9007199254740993,"negative":-9007199254740995, "amount":1.00,"text":"a}b" }\n'
  assert.equal(reportBody(raw),raw)
  for(const extra of [{},{confirmation:'a"b',min_indices:50},{version:1},{run_at:'2026-01-01'}]){
    const body=reportBody(raw,extra)
    assert.ok(body.includes(raw))
    assert.deepEqual(JSON.parse(body),{report:JSON.parse(raw),...extra})
  }
  for(const bad of ['null','[]','12','{},"b":1','{}{}','"report"'])assert.throws(()=>reportBody(bad,{}),SyntaxError)
  assert.throws(()=>reportBody('{}',{report:{}}))
})
