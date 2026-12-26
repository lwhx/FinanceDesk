import { test } from 'node:test'
import assert from 'node:assert/strict'
import { stamp } from '../src/monitor.ts'
import { fieldValue } from '../src/sections.ts'

test('部署核对、备份、监控和 MCP 时间按同一时区显示，跨午夜不依赖浏览器设置', () => {
  const original = process.env.TZ
  try {
    process.env.TZ = 'America/Los_Angeles'
    const unix = Date.parse('2026-12-26T08:03:53Z') / 1000
    for (const value of [unix,'2026-12-26T00:03:53-08:00','2026-12-26T16:03:53+08:00','2026-12-26T08:03:53.123456Z']) {
      assert.equal(stamp(value), '2026/12/26 16:03:53')
      assert.equal(stamp(value,'Asia/Shanghai'), stamp(unix))
      assert.equal(stamp(value,'America/Los_Angeles'), '2026/12/26 00:03:53')
    }
    assert.equal(stamp('2026-12-25T16:00:00Z'), '2026/12/26 00:00:00')
    assert.equal(stamp(null), '—')
    assert.equal(stamp(undefined), '—')
  } finally {
    if (original === undefined) delete process.env.TZ
    else process.env.TZ = original
  }
})

test('仅将有明确时区的归档时间换算为北京时间，原始日期、无时区和异常值保持原样', () => {
  for (const key of ['published_at','acquired_at','confirmed_at']) {
    assert.equal(fieldValue(key,'2026-12-25T18:00:00Z'), '2026/12/26 02:00:00（北京时间）')
    for (const input of ['2026-12-25','2026-12-25T18:00:00','2026-02-30T11:12:13Z','未核实']) {
      assert.equal(fieldValue(key, input), undefined)
      assert.equal(stamp(input), input)
    }
  }
  assert.equal(fieldValue('title','2026-12-25T18:00:00Z'), undefined)
})
