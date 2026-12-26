import test from 'node:test'
import assert from 'node:assert/strict'
import { tradeDefaults } from '../src/portfolio.ts'

test('从未建账日期进入只预选期初类型和日期，常规交易日志仍默认今天买入',()=>{
  const today='2026-12-26'
  assert.deepEqual(tradeDefaults(today,'2026-12-22'),{side:'opening',day:'2026-12-22',clock:'00:00:00'})
  assert.deepEqual(tradeDefaults(today),{side:'buy',day:today,clock:'09:30:00'})
})
