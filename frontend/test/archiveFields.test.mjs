import {test} from 'node:test'
import assert from 'node:assert/strict'
import {groupFields,layoutFields} from '../src/archiveFields.ts'

test('板块同义列按原始数值合并，缺一侧不丢失，保留全部额外字段',()=>{
  const rows = Array.from({length:94},(_,i)=>Object.freeze({
    name:'板块'+i,sector_name:'板块'+i,change_pct:'1.9333300',price_change_ratio_pct:1.93333,
    turnover_cny:5514000000,...(i<89?{turnover:'5514000000.00'}:{}),rank:i+1,thscode:'881000.TI',
    open_price:100,high_price:120,low_price:95,prev_price:99,last_price:103,volume:200,
    trade_date:'2026-12-25',source_ids:['src'],scope:'sample'
  }))
  const fields = rows.map(row=>groupFields(row,'sector_rankings'))
  const result = layoutFields(fields,'sector_rankings')
  assert.equal(result.combined,94+94+89)
  assert.equal(result.disputed,0)
  assert.ok(result.visible.includes('pct_change') && result.visible.includes('turnover_cny'))
  assert.ok(result.extra.includes('prev_price') && result.extra.includes('source_ids'))
  assert.deepEqual(new Set([...result.visible,...result.extra]),new Set(fields[0].keys()))
  assert.deepEqual(fields.at(-1).get('turnover_cny').fields,['turnover_cny'])
  assert.equal(rows[0].change_pct,'1.9333300')
  const quote=groupFields({unit:'%',turnover:12000,turnover_cny:12000,change_pct:1,pct_change:'1.000'},'market_indices')
  assert.equal(layoutFields([quote],'market_indices').disputed,0)
})

test('同口径才合并，数值舍入后相同或单位冲突须并列原值',()=>{
  for (const row of [
    {turnover:'9007199254740992',turnover_cny:'9007199254740993'},
    {turnover:1,turnover_cny:'1.0',turnover_unit:'亿元'},
    {pct_change:'1.0001',change_pct:'1.0002'},
    {pct_change:'1',change_pct:1,change_pct_unit:'ratio'},
    {sector_name:'同名甲',name:'同名乙'}
  ]) {
    const fields = groupFields(row,'sector_rankings')
    assert.equal(layoutFields([fields],'sector_rankings').disputed,1)
    assert.equal([...fields.values()].find(g=>g.conflict).fields.length,2)
  }
  assert.equal(groupFields({up_count:1,advance_count:2},'market_sentiment').get('advance_count').conflict,true)
  assert.equal(groupFields({amount_cny:'2',turnover_cny:2},'market_funds').size,1)
  assert.equal(groupFields({turnover:1,turnover_sh_sz:1,turnover_sh_sz_bj:1},'market_summary').size,3)
  assert.equal(groupFields({name:'甲',sector_name:'甲'},'stock_research').size,2)
  assert.equal(groupFields({name:null,sector_name:'甲'},'sector_rankings').get('name').fields[0],'sector_name')
})
