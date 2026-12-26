import {test} from 'node:test'
import assert from 'node:assert/strict'
import {archiveJson, parseArchiveJson} from '../src/archiveJson.ts'
import {groupFields} from '../src/archiveFields.ts'
import {api} from '../src/api.ts'

const raw=String.raw`{"id":9007199254740993,"note":"编号 \"9007199254740994\"","1":-9007199254740995,"code":"000823","data":[1,0.12,1e-3,false,null,{"turnover":9007199254740992,"turnover_cny":9007199254740993}]}`

test('long integers keep their numeric type, escaped text, ordering and conflicting aliases',()=>{
  assert.throws(()=>parseArchiveJson('[09007199254740993]'),SyntaxError)
  const value=parseArchiveJson(raw)
  assert.equal(value.id,9007199254740993n)
  assert.equal(value['1'],-9007199254740995n)
  assert.equal(value.note,'编号 "9007199254740994"')
  assert.equal(value.code,'000823')
  assert.deepEqual(value.data.slice(0,5),[1,0.12,0.001,false,null])
  const row=value.data.at(-1)
  assert.equal(groupFields(row,'sector_rankings').get('turnover_cny').conflict,true)
  assert.equal(groupFields({...row,turnover:'9007199254740993'},'sector_rankings').get('turnover_cny').conflict,false)
  assert.match(archiveJson(value,2),/"id": 9007199254740993,/)
  assert.deepEqual(parseArchiveJson(archiveJson(value)),value)
  assert.equal(typeof parseArchiveJson('9007199254740991'),'number')
})
test('formal and test report, stock details and migration previews all use the exact reader',async t=>{
  t.mock.method(globalThis,'fetch',async ()=>new Response(raw))
  for (const path of ['/reports/2026-12-25','/reports/2026-12-25?test=true','/stocks/SZ/000823','/test-migrations/2026-12-23/1?review=true']) {
    assert.equal((await api(path)).id,9007199254740993n)
  }
})

test('冲突字段为嵌套对象时可安全展示原始数值',async()=>{
  const {conflictValue}=await import('../src/archiveJson.ts')
  const data=parseArchiveJson('{"turnover_cny":{"value":9007199254740993},"amount_cny":9007199254740992}')
  assert.ok(groupFields(data,'market_funds').get('turnover_cny').conflict)
  assert.equal(conflictValue(data.turnover_cny),'{"value":9007199254740993}')
  assert.equal(conflictValue(data.amount_cny),'9007199254740992')
})
