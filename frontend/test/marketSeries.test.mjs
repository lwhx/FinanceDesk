import assert from 'node:assert/strict'
import { test } from 'node:test'
import { dailySeries } from '../src/marketSeries.ts'

function project(rows, section = 'sector_rankings', status = 'verified') {
  return dailySeries({
    trade_date: '2026-01-09',
    data_quality: { [section]: { status } },
    [section]: rows,
  }, section)
}

test('only verified, same-day changes are displayed, including named legacy rows', () => {
  const rows = [
    { name: '错日', trade_date: '2026-01-08', pct_change: 3 },
    { name: '旧版', pct_change: '1.25' },
    { name: '平盘', trade_date: '2026-01-09', pct_change: 0 },
  ]
  assert.deepEqual(project(rows).map(x => [x.name, x.label]), [['旧版', '+1.25%'], ['平盘', '0.00%']])
  assert.deepEqual(project(rows, 'sector_rankings', 'pending'), [])
  assert.deepEqual(dailySeries(undefined, 'sector_rankings'), [])
})

test('ambiguous sector and index IDs are excluded as a group before value filtering', () => {
  assert.deepEqual(project([
    { series_id: 'dup', name: 'A', pct_change: 2 },
    { series_id: 'dup', name: 'B' },
    { thscode: '123456.ti', name: 'C', pct_change: 5 },
    { thscode: '123456.TI', name: 'D', pct_change: 6 },
  ]), [])
  const rows = project([
    { market: 'SH', code: '000001', pct_change: 1 },
    { market: 'SZ', code: '000001', pct_change: -2 },
    { market: 'SH', code: '000001', pct_change: 3 },
  ], 'market_indices')
  assert.deepEqual(rows.map(x => x.id), ['SZ:000001'])
})

test('invalid values never become a zero-valued sector', () => {
  const changes = [false, true, '', null, '2%', '0x10', -101, 10001, '1.234567891', -100, 10000]
  const rows = changes.map(pct_change => ({ name: '板块', pct_change }))
  assert.deepEqual(project(rows).map(x => x.change), [-100, 10000])
})
