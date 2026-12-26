import assert from 'node:assert/strict'
import { test } from 'node:test'
import { formatFinance } from '../src/financeFormat.ts'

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
  assert.deepEqual(formatFinance('max_drawdown_pct', '2.0500'), { text: '2.0500%', raw: '2.0500', tone: 'down' })
  assert.equal(formatFinance('contribution_pct', '2.0500').text, '+2.0500 个百分点')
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
