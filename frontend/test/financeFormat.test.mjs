import assert from 'node:assert/strict'
import { test } from 'node:test'
import { formatFinance, financeUnitCompatible, quoteContext, rawFieldUnit } from '../src/financeFormat.ts'

test('每日复盘的市场数据以元及百分数为原始口径，保留原值', () => {
  assert.deepEqual(formatFinance('turnover', 1360640636800), { text: '1.36 万亿元', raw: '1360640636800', tone: '' })
  assert.deepEqual(formatFinance('turnover_sh_sz', '1351545820000'), { text: '1.35 万亿元', raw: '1351545820000', tone: '' })
  assert.deepEqual(formatFinance('turnover_sh_sz_change_pct', '-9.3'), { text: '-9.30%', raw: '-9.3', tone: 'down' })
  assert.deepEqual(formatFinance('up_count', 2146), { text: '2,146', raw: '2146', tone: 'up' })
  assert.deepEqual(formatFinance('down_count', 3261), { text: '3,261', raw: '3261', tone: 'down' })
})

test('大额资金按万进位，舍入跨界正确，数值缩放不修改原始精度', () => {
  assert.equal(formatFinance('amount_cny', '9999.9900').text, '9,999.9900 元')
  assert.equal(formatFinance('turnover_sh_sz_bj', 10000).text, '1.00 万元')
  assert.equal(formatFinance('turnover_cny', 10050).text, '1.01 万元')
  assert.equal(formatFinance('turnover_sh_sz_cny', 99999999).text, '1.00 亿元')
  assert.equal(formatFinance('turnover_sh_sz_bj_cny', '999999999999.99').text, '1.00 万亿元')
  assert.equal(formatFinance('turnover', '9007199254740993.01').text, '9,007.20 万亿元')
  assert.deepEqual(formatFinance('net_inflow_cny', '-322222222.00'), { text: '-3.22 亿元', raw: '-322222222.00', tone: 'down' })
  assert.equal(formatFinance('institution_net_amount', 123456).text, '+12.35 万元')
  assert.equal(formatFinance('main_net_inflow_cny', 120000000).text, '+1.20 亿元')
})

test('持仓、单价、盈亏与数量不缩写，不取整，不将负摊薄成本视为亏损', () => {
  assert.equal(formatFinance('market_value_cny', '9007199254740993.01').text, '9,007,199,254,740,993.01 元')
  assert.deepEqual(formatFinance('net_unit_cost_cny', '-0.2420'), { text: '-0.2420 元', raw: '-0.2420', tone: '' })
  assert.equal(formatFinance('close', '0.843').text, '0.843')
  assert.equal(formatFinance('quantity', 1234567).text, '1,234,567')
  assert.equal(formatFinance('daily_pnl_cny', '0.00').tone, '')
  assert.equal(formatFinance('unrealized_pnl', '-1000').tone, 'down')
  assert.deepEqual(formatFinance('period_snapshot_daily_pnl_cny', '12345.60'), { text: '+12,345.60 元', raw: '12345.60', tone: 'up' })
})

test('涨跌率与权重、回撤及百分点使用各自含义，零值保持中性', () => {
  for (const field of ['pct_change', 'price_change_ratio_pct', 'change_pct', 'period_return_pct', 'median_change_pct']) {
    assert.deepEqual(formatFinance(field, '1.2'), { text: '+1.20%', raw: '1.2', tone: 'up' })
    assert.deepEqual(formatFinance(field, '-0.0'), { text: '0.00%', raw: '-0.0', tone: '' })
    assert.equal(formatFinance(field, 1e-8).text, '+0.00000001%')
  }
  assert.equal(formatFinance('weight_pct', 20).text, '20.00%')
  assert.equal(formatFinance('turnover_rate_pct', 6.5).tone, '')
  assert.deepEqual(formatFinance('max_drawdown_pct', '2.0500'), { text: '2.05%', raw: '2.0500', tone: 'down' })
  assert.equal(formatFinance('contribution_pct', '2.0500').text, '+2.05 个百分点')
  assert.equal(formatFinance('net_pct_of_turnover', '-1').tone, 'down')
  assert.equal(formatFinance('limit_up_count', 0).tone, '')
})

test('不改写代码、日期、ID、自由文本、含单位的值或冲突口径', () => {
  for (const field of ['code', 'ticker', 'version', 'date', 'trade_date', 'token_id', 'series_id', 'note', 'rank', 'disk_used_pct']) {
    assert.equal(formatFinance(field, '000530'), undefined)
  }
  for (const raw of [null, undefined, false, true, [], {}, Infinity, NaN, '', '1.5%', '1.5 万元', '1,000', '0x10', '1e8', '3.4 后市观察', '2'.repeat(200)]) {
    assert.equal(formatFinance('turnover', raw), undefined)
    assert.equal(formatFinance('pct_change', raw), undefined)
  }
  assert.equal(formatFinance('change_pct', 0.02, { unit: 'fraction' }), undefined)
  assert.equal(formatFinance('pct_change', 2, { change_pct_unit: 'ratio' }), undefined)
  assert.equal(formatFinance('pct_change', 2, { unit: 'percent' }).text, '+2.00%')
  assert.equal(formatFinance('turnover', 12000, { turnover_unit: '亿元' }), undefined)
  assert.equal(formatFinance('turnover_sh_sz_change_pct', 0.02, { turnover_sh_sz_change_pct_unit: 'fraction' }), undefined)
  assert.equal(formatFinance('amount', 12000, { unit: 'USD' }), undefined)
})

test('历史复盘中的封板率、炸板率、成交额变化估算和大额资金统一口径', () => {
  for (const [field, value, text, tone] of [
    ['break_rate_pct', '41.17647058823529', '41.18%', ''],
    ['non_st_seal_rate_pct', 61.53846, '61.54%', ''],
    ['seal_rate_pct', '73.81', '73.81%', ''],
    ['median_change_pct', -3.212435, '-3.21%', 'down'],
    ['turnover_change_cny_approx', 28200000000, '+282.00 亿元', 'up'],
    ['turnover_change_pct_approx', '2.36', '+2.36%', 'up'],
    ['change_amount_cny', '-112700000000', '-1,127.00 亿元', 'down'],
    ['sh_turnover_cny', 556386300000, '5,563.86 亿元', ''],
    ['sz_turnover_cny', 670110910000, '6,701.11 亿元', ''],
    ['ice_stock_prior_session_margin_balance_approx', 333000000, '3.33 亿元', ''],
    ['buy_top5_cny', 556386, '55.64 万元', ''],
    ['non_st_limit_up_count', 24, '24', 'up'],
    ['non_st_limit_down_count', 66, '66', 'down'],
    ['amount_change_pct', '1.93333', '+1.93%', 'up'],
    ['daily_price_difference_cny', '-1.0001', '-1.0001 元', 'down'],
    ['volume_shares', 123456, '123,456', ''],
  ]) assert.deepEqual(formatFinance(field, value), { text, tone, raw: String(value) }, field)
})

test('百分数精确舍入、极小变化保留方向，报价与 ETF 单价保留有效精度', () => {
  for (const [value, text] of [
    ['1.005', '+1.01%'], ['-1.005', '-1.01%'], ['999.999', '+1,000.00%'],
    ['-0.0040', '-0.004%'], ['-0.0000', '0.00%'], ['0.005', '+0.01%'],
  ]) assert.equal(formatFinance('change_pct', value).text, text)
  assert.equal(formatFinance('open', 12).text, '12.00')
  assert.equal(formatFinance('close', '13.1000', {asset_type:'stock'}).text, '13.10')
  assert.equal(formatFinance('last_price', '0.70', {security_type:'ETF'}).text, '0.700')
  assert.equal(formatFinance('unit_price_cny', '1.23', {asset_type:'etf'}).text, '1.230 元')
  assert.equal(formatFinance('price', '0.83651', {type:'etf'}).text, '0.83651')
  assert.equal(formatFinance('average_cost_cny', '13.010007').text, '13.010007 元')
})

test('混合行使用字段单位，保留不兼容单位的原始值', () => {
  const quote = Object.freeze({unit:'%', change_pct:1.93333, turnover_cny:5514000000})
  assert.equal(formatFinance('change_pct', quote.change_pct, quote).text, '+1.93%')
  assert.equal(formatFinance('turnover_cny', quote.turnover_cny, quote).text, '55.14 亿元')
  assert.equal(formatFinance('turnover_cny', 12000, {...quote, turnover_cny_unit:'亿元'}), undefined)
  assert.equal(formatFinance('turnover_cny', 12000, {turnover_cny_unit:'元',unit:'万元'}).text, '1.20 万元')
  assert.equal(formatFinance('turnover_change_cny_approx', 12000, {turnover_change_cny_unit:'万元'}), undefined)
  assert.equal(formatFinance('turnover_change_pct_approx', 2, {turnover_change_pct_approx_unit:'ratio'}), undefined)
  assert.equal(formatFinance('market_value_cny', 32000, {unit:'股',quantity:3000}).text, '32,000 元')
  assert.equal(formatFinance('amount_cny', 1000, {amount_cny_unit:null}), undefined)
  assert.equal(formatFinance('amount_cny', 1000, {unit:null}), undefined)
  for (const field of ['turnover', 'turnover_cny']) {
    assert.equal(financeUnitCompatible({...quote, turnover:quote.turnover_cny}, field), true)
    assert.equal(financeUnitCompatible({...quote, [field + '_unit']:'%'}, field), false)
  }
  assert.equal(financeUnitCompatible({unit:'%', turnover:1.23, change_pct:0.2}, 'turnover'), false)
  assert.equal(financeUnitCompatible({unit:'%', turnover:1.23, turnover_cny:1.23}, 'turnover'), false)
})

test('冲突值只采用字段自己的单位或同种度量的行单位', () => {
  const mixed = Object.freeze({ unit:'%', change_pct:1.23, turnover_cny:100000000, turnover:200000000 })
  for (const k of ['name','index_name','turnover','turnover_cny','advance_count']) assert.equal(rawFieldUnit(mixed,k), '')
  assert.equal(rawFieldUnit(mixed,'change_pct'), '%')
  assert.equal(rawFieldUnit({unit:'万元'},'change_pct'), '')
  assert.equal(rawFieldUnit({unit:'万元'},'amount_cny'), '万元')
  assert.equal(rawFieldUnit({...mixed, turnover_unit:'亿元'},'turnover'), '亿元')
  assert.equal(rawFieldUnit({...mixed, change_pct_unit:null},'change_pct'), '')
})

test('持仓、交易与日 K 的 ETF 行情精度一致，代码本身不作类型证据', () => {
  const stock = {market:'SH',code:'588710',name:'示例'}
  const entries = [{data:{...stock,asset_type:'etf'}}]
  const view = (s,rows) => formatFinance('close','0.8300',quoteContext(s,rows)).text
  assert.equal(view(stock), '0.83')
  assert.equal(view(stock,entries), '0.830')
  assert.equal(view({...stock,asset_type:'stock'},entries), '0.83')
  assert.equal(view({...stock,name:'示例ETF'}), '0.830')
  assert.equal(view({...stock,market:'SZ'},entries), '0.83')
  assert.equal(view({...stock,code:'588000'},entries), '0.83')
  for (const key of ['open','high','low','close']) {
    assert.equal(formatFinance(key,'1.2034',quoteContext(stock,entries)).text, '1.2034')
    assert.equal(formatFinance(key,'1.2',quoteContext(stock,entries)).text, '1.200')
  }
})

import { fieldLabel,fieldValue } from '../src/sections.ts'
import {groupFields,layoutFields} from '../src/archiveFields.ts'
test('龙虎榜字段及折叠列成交量保留原始口径',()=>{
  for(const [field,label] of [['buy_one_concentration_pct','买一集中度'],['sell_one_concentration_pct','卖一集中度'],
    ['seat_amount_unit','席位金额单位'],['institution_note','机构说明']]){
    assert.equal(fieldLabel(field),label)
    if(field.endsWith('_pct'))assert.equal(formatFinance(field,10.1,{}).text,'10.10%')
  }
  assert.equal(fieldValue('seat_amount_unit','CNY'),'元')
  const row={volume:1200,volume_unit:'lots',code:'000001',name:'示例',open:3,high:3,low:3,close:3,
    market:'SZ',date:'2026-12-18',trade_date:'2026-12-18',source_ids:['s'],change_pct:0}
  const columns=layoutFields([groupFields(row,'stock_daily')],'stock_daily')
  assert.ok(columns.visible.includes('volume')&&columns.extra.includes('volume_unit'))
  assert.deepEqual(formatFinance('volume',row.volume,row),{text:'1,200 手',raw:'1200',tone:''})
  for (const [unit,expected] of [['units','份'],['shares','股'],['万股','万股'],['万份','万份']])
    assert.equal(formatFinance('volume',12,{volume_unit:unit}).text,'12 '+expected)
  assert.match(formatFinance('volume',12,{}).text,/未注明/)
  assert.match(formatFinance('volume_shares',12,{volume_shares_unit:'lots'}).text,/待核对/)
  assert.match(formatFinance('volume',12,{volume_unit:'手',lot_size:10}).text,/待核对/)
})
