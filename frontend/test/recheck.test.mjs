import { test } from 'node:test'
import assert from 'node:assert/strict'
import { finding, moduleCoverage, verificationCoverage, percentage, scan, summarize } from '../src/recheck.ts'

function row(day, kind = 'post_market') {
  return { trade_date: day, report_type: kind, version: 1, quality: {
    modules: { a: 'verified', b: 'partial', c: 'pending', d: 'not_applicable' },
    counts: { verified: 1, partial: 1, pending: 1, not_applicable: 1 },
    empty_modules: ['c'],
    statistics: { market_indices: { usable: 2, total: 3 }, sector_rankings: { usable: 0, total: 0 }, closes: { usable: 1, total: 1 } },
    warnings: ['a.invalid_value', 'a.invalid_value']
  } }
}

test('coverage excludes inapplicable modules, non-closing quotes and unreadable reports', () => {
  const a = row('2026-01-02')
  const b = row('2026-01-02', 'intraday')
  b.quality.statistics.market_indices = { usable: 1, total: 1 }
  const broken = { ...a, trade_date: '2026-01-01', quality: null }
  const stats = summarize([a, b, broken].map(finding))
  assert.deepEqual(stats.complete, { usable: 4, total: 6 })
  assert.deepEqual(stats.verified, { usable: 2, total: 6 })
  assert.equal(percentage(moduleCoverage(a.quality)), '66.7%')
  assert.deepEqual(stats.days, [['2026-01-01', { usable: 0, total: 0 }], ['2026-01-02', stats.complete]])
  assert.equal(percentage(stats.data.market_indices), '75%')
  assert.equal(percentage(stats.data.sector_rankings), '—')
  assert.equal(stats.data.closes.total, 1)
  assert.equal(stats.unreadable, 1)
  assert.equal(stats.affected, 3)
  assert.deepEqual(Object.fromEntries(stats.issues), { 'a.invalid_value': 2, 'c.empty_module': 2, report_unreadable: 1 })
})

test('scan stops at the page boundary and resumes only at a completed chunk', async () => {
  const task = { from: 20, next: 20, until: 40, total: 43, all: false }
  let active = true
  const records = []
  const read = async (offset, limit) => ({ items: Array.from({length:limit}, () => row('2026-01-01')), more: offset + limit < task.total })
  const commit = (found, next) => { records.push(...found); task.next = next; active = false }
  await scan(task, read, () => active, commit)
  assert.equal(task.next, 30)
  active = true
  await scan(task, read, () => active, commit)
  assert.equal(task.next, 40)
  assert.deepEqual(records.map(r => r.offset), Array.from({length:20}, (_,i) => 20+i))
  active = true
  await scan({...task, until:43, all:true}, read, () => active, commit)
  assert.equal(records.length, 23)
  assert.equal(task.next, 43)
})

test('stale replies are discarded and malformed or partial pages cannot report success', async () => {
  const task = { from: 0, next: 0, until: 1, total: 1, all: true }
  let active = true
  const late = async () => { active = false; return { items: [row('2026-01-02')], more: false } }
  await scan(task, late, () => active, assert.fail)
  for (const result of [{ items: [], more: false }, { items: [row('2026-01-02')], more: true },
    { items: [{ quality: {} }], more: false }]) {
    await assert.rejects(scan(task, async () => result, () => true, assert.fail), /inconsistent_recheck_page/)
  }
})

test('内容齐全并不保证所有来源已核实或行情可用',()=>{
  const report=row('2026-12-25')
  report.quality.empty_modules=[]
  report.quality.statistics.sector_rankings={usable:0,total:94}
  assert.equal(percentage(moduleCoverage(report.quality)),'100%')
  assert.equal(percentage(verificationCoverage(report.quality)),'33.3%')
  assert.equal(percentage(summarize([finding(report,0)]).data.sector_rankings),'0%')
})

import { metricCoverage, matchesCoverage } from '../src/recheck.ts'

test('行情快筛区别零可用、无样本、不适用和无法解析，按原始比值判定阈值',()=>{
  const a=row('2026-01-01')
  const matches=(key,min=80)=>matchesCoverage(a,'coverage:'+key,min)
  assert.equal(matches('empty'),true)
  assert.equal(matches('zero'),false)
  assert.equal(matches('market_indices'),true)
  assert.equal(matches('market_indices',66),false)
  assert.equal(matches('sector_rankings'),false)
  a.quality.modules.sector_rankings='not_applicable'
  assert.equal(matches('empty'),false)
  a.quality.statistics.market_indices={usable:4,total:5}
  assert.equal(matches('market_indices'),false)
  a.quality.statistics.closes={usable:0,total:3}
  assert.equal(matches('zero'),true)
  assert.equal(matches('closes'),true)
  a.report_type='intraday'
  assert.equal(matches('closes'),false)
  assert.equal(matches('zero'),false)
  assert.equal(metricCoverage(a,'closes'),undefined)
  a.quality=null
  assert.equal(matches('empty'),false)
  assert.equal(matches('zero'),false)
})

import { metricText } from '../src/recheck.ts'
test('不适用与无样本分离，汇总、逐份对照与快筛同口径',()=>{
  const a=row('2026-12-25')
  Object.assign(a.quality.modules,{sector_rankings:'not_applicable',portfolio_snapshot:'not_applicable',stock_daily:'not_applicable'})
  a.quality.statistics.closes={usable:0,total:0}
  assert.equal(metricText(a,'closes'),'不适用')
  assert.equal(matchesCoverage(a,'coverage:empty',80),false)
  a.quality.statistics.closes.total=1
  assert.equal(matchesCoverage(a,'coverage:zero',80),false)
  assert.equal(summarize([finding(a,1)]).data.closes.total,0)
  a.quality.modules.stock_daily='pending'
  a.quality.statistics.closes.total=0
  assert.equal(metricText(a,'closes'),'无样本')
  assert.equal(matchesCoverage(a,'coverage:empty',80),true)
  a.report_type='intraday'
  assert.equal(metricText(a,'closes'),'不适用')
})
test('快筛整数边界不会显示为已达标，微小正值不会变为零',()=>{
  const a=row('2026-12-25')
  for (const [usable,total,threshold,display,low] of [[3999,5000,80,'<80%',true],[2999,3000,100,'<100%',true],
      [4,5,80,'80%',false],[1,1,100,'100%',false],[1,5000,1,'<0.1%',true],[0,1000,1,'0%',true]]) {
    const stat=a.quality.statistics.closes={usable,total}
    assert.equal(percentage(stat),display)
    assert.equal(matchesCoverage(a,'coverage:closes',threshold),low)
  }
})

test('汇总适用报告和无样本数量时排除不适用和损坏行',()=>{
  const a=row('2026-12-25'), b=row('2026-12-24','intraday')
  b.quality.modules.sector_rankings='not_applicable'
  const stats=summarize([a,b,{...a,quality:null}].map(finding))
  assert.deepEqual(stats.samples.closes,{applicable:1,empty:0})
  assert.deepEqual(stats.samples.sector_rankings,{applicable:1,empty:1})
  assert.deepEqual(stats.samples.market_indices,{applicable:2,empty:0})
})
