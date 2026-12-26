import assert from 'node:assert/strict'
import { test } from 'node:test'
import { dailySeries } from '../src/marketSeries.ts'
import { chartSummary, rowRanges } from '../src/qualityHints.ts'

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

test('provider aliases remain percentage points, never overwrite the original row', () => {
  const rows = [
    Object.freeze({ series_id:'s1', sector_name:'板块A', change_pct:'-1.23', unit:'percent' }),
    { thscode:'881129.TI', price_change_ratio_pct:'1.00', price_change_ratio_pct_unit:'%' },
    { market:'SH', code:'000001', pct_change:0, change_pct:'0.00' },
  ]
  assert.deepEqual(project(rows).map(x => [x.name, x.label]), [
    ['板块A', '-1.23%'], ['881129.TI', '+1.00%'], ['000001', '0.00%'],
  ])
  assert.equal('pct_change' in rows[0], false)
  assert.equal(project(rows, 'market_indices')[2].displayOnly, false)
  assert.equal(project([{name:'旧数据',pct_change:0}])[0].displayOnly, true)
})

test('incompatible aliases, units and wrong-day records cannot enter the daily chart', () => {
  const bad = [
    { pct_change:1, change_pct:2 }, { change_pct:null }, { change_pct:3, unit:'ratio' },
    { change_pct:5, change_pct_unit:'basis points' }, { change_pct:3, pct_change:null },
    { price_change_ratio_pct:'1.23%' }, { change_pct:'1', trade_date:'2026-01-08' },
    { pct_change:2, verification_status:'unverified' },
  ]
  assert.deepEqual(project(bad.map((row,i)=>({series_id:'s'+i, ...row}))), [])
})

test('partial sections require the same version’s approved row indexes and explicit dated evidence', () => {
  const day = '2026-01-09'
  const accepted = {source_ids:['a'], verification_status:'verified', change_pct:1, trade_date:day}
  const report = {
    trade_date:day, data_quality:{market_indices:{status:'partial',source_ids:['a']}},
    data_sources:[{id:'a', status:'verified', data_date:day}],
    market_indices:[
      {...accepted,series_id:'s1',source_ids:['b']},
      {...accepted,series_id:'s2'},
      {...accepted,series_id:'s3',trade_date:undefined},
      {...accepted,series_id:'s4',verification_status:'partial'},
    ],
  }
  assert.deepEqual(dailySeries(report,'market_indices'),[])
  const quality = {rows:{market_indices:{usable_indices:[1]}}}
  assert.deepEqual(dailySeries(report,'market_indices',quality).map(x=>x.id),['s2'])
  report.data_quality.market_indices.status = 'verified'
  assert.deepEqual(dailySeries(report,'market_indices',quality).map(x=>x.id),['s2'])
  report.data_quality.market_indices.status = 'unverified'
  assert.deepEqual(dailySeries(report,'market_indices',quality),[])
})

test('chart explains aliases, excluded rows and unavailable records', () => {
  const quality = {
    rows:{sector_rankings:{alias_count:1,reasons:{unverified_source:2,alias_conflict:1}}},
    statistics:{sector_rankings:{total:4,usable:1}}, warnings:[],
  }
  const message = chartSummary(quality,'sector_rankings')
  assert.match(message,/可统计 1 \/ 4 条/)
  assert.match(message,/兼容字段 1 条/)
  assert.match(message,/2 条缺少与交易日匹配的已核实来源/)
  assert.match(message,/1 条涨跌幅字段数值冲突/)
  quality.statistics.sector_rankings = {total:0,usable:0}
  assert.match(chartSummary(quality,'sector_rankings'),/未收录/)
})

test('named verified rows without a stable ID are display-only, including explicit evidence', () => {
  const report = {
    trade_date:'2026-01-09',data_quality:{sector_rankings:{status:'verified'}},
    sector_rankings:[
      {name:'旧数据',pct_change:0},
      {name:'已核实',pct_change:1,verification_status:'verified'},
      {name:'已核实来源',pct_change:-1,source_ids:['s']},
      {name:'未核实来源',pct_change:2,source_ids:[]},
      {name:'不可用',pct_change:0,verification_status:'unverified'},
      {name:'标识重复',series_id:'dup',pct_change:0},
      {name:'标识重复',series_id:'dup',pct_change:1},
    ],
  }
  const quality = {rows:{sector_rankings:{usable_indices:[],display_only_indices:[0,1,2]}}}
  const rows = dailySeries(report,'sector_rankings',quality)
  assert.deepEqual(rows.map(item=>item.name), ['旧数据','已核实','已核实来源'])
  assert.ok(rows.every(item=>item.displayOnly))
  assert.deepEqual(dailySeries(report,'sector_rankings').map(item=>item.name), ['旧数据','已核实'])
  report.data_quality.sector_rankings.status='partial'
  assert.deepEqual(dailySeries(report,'sector_rankings',quality),[])
})

test('quality view groups consecutive coordinates and uses human row numbers', () => {
  assert.equal(rowRanges([0,1,2,6,8,9,13]),'1–3、7、9–10、14')
  assert.equal(rowRanges([]),'')
})

test('汇总优先使用指数或板块名称，数字与十进制字符串的极小涨幅显示一致', () => {
  const sample = { market:'SH',code:'000001',index_name:'上证指数' }
  for (const pct_change of [1e-8, '0.00000001']) {
    const rows = project([{...sample,pct_change}], 'market_indices')
    assert.equal(rows[0].label,'+0.00000001%')
    assert.equal(rows[0].name,'上证指数')
  }
  for (const pct_change of [1e-9, '1e-8', '0.000000001']) {
    assert.deepEqual(project([{...sample,pct_change}], 'market_indices'), [])
  }
  const sector = project([{sector_name:'芯片', thscode:'881001.TI',pct_change:-1.005}])
  assert.equal(sector[0].name,'芯片')
  assert.equal(sector[0].label,'-1.01%')
})

test('复检排除的旧版无标识行不能绕过日历或来源时间限制',()=>{
  const report={trade_date:'2026-01-05',data_quality:{market_indices:{status:'verified'}},
    market_indices:[{name:'旧记录',pct_change:2}]}
  const quality={rows:{market_indices:{usable_indices:[],reasons:{invalid_source_time:1}}}}
  assert.deepEqual(dailySeries(report,'market_indices',quality),[])
})
