import {test} from 'node:test'
import assert from 'node:assert/strict'
import {fields, fieldLabel, fieldValue, qualityFieldLabel, qualityLabels, labels} from '../src/sections.ts'
import {mcpScopeOptions, scopeLabel, oauthErrorLabel} from '../src/mcpScopes.ts'

test('daily review, market breadth and common modules have readable labels', () => {
  assert.equal(fieldLabel('turnover_sh_sz'), '沪深成交额')
  assert.equal(fieldLabel('turnover_sh_sz_change_pct'), '沪深成交额变化幅度')
  assert.equal(fieldLabel('up_count'), '上涨家数')
  assert.equal(fieldLabel('down_count'), '下跌家数')
  assert.equal(fieldLabel('report_markdown'), '复盘正文')
  for (const key of [
    ...Object.keys(labels), 'schema_version', 'report_type', 'is_test', 'trade_date', 'timezone',
    'generated_at', 'base_version', 'conclusion', 'data_quality', 'id', 'provider', 'tool',
    'acquired_at', 'data_date', 'status', 'source_ids', 'note', 'verification_status',
    'advance_count', 'decline_count', 'limit_up_count', 'limit_down_count', 'market_scope',
    'net_inflow_cny', 'net_inflow_method', 'price_basis', 'sector_name', 'direction', 'condition',
    'institution_net_pct_of_turnover', 'asset_type', 'cost_cny', 'risk_level', 'event_date',
  ]) {
    assert.ok(Object.hasOwn(fields, key), key)
    assert.match(fieldLabel(key), /\p{Script=Han}/u, key)
  }
  for (const key of Object.keys(fields).filter(k => /_(pct|cny)$/.test(k))) {
    assert.doesNotMatch(fieldLabel(key), /[%％元]/, key)
  }
})

test('quality diagnostics handle dotted paths, alternative columns and shared aliases', () => {
  assert.equal(qualityFieldLabel('data_quality.portfolio_snapshot.status'), '数据质量 · 持仓快照 · 状态')
  assert.equal(qualityFieldLabel('series_id / market / code'), '序列标识 / 市场 / 代码')
  assert.equal(qualityFieldLabel('turnover_cny / amount_cny'), '成交额')
  assert.equal(qualityFieldLabel('pct_change / change_pct / price_change_ratio_pct'), '涨跌幅 / 涨跌幅（兼容字段） / 价格涨跌幅')
})

test('enum translations are scoped to the declared field', () => {
  for (const [key, input, label] of [
    ['direction', 'bullish', '看涨'], ['direction', 'neutral', '中性'], ['type', 'sector', '板块'],
    ['verification_mode', 'conditional', '有条件'], ['price_basis', 'unadjusted', '未复权'],
    ['report_type', 'intraday', '开盘分析'], ['asset_type', 'stock', '股票'], ['side', 'sell', '卖出'],
    ['source', 'manual', '网页导入'], ['status', 'duplicate', '重复提交'], ['op', 'gte', '大于或等于'],
    ['is_open', 1, '开市'], ['is_open', 0, '休市'], ['is_test', true, '测试'], ['is_test', false, '正式'],
  ]) assert.equal(fieldValue(key, input), label)
  assert.equal(fieldValue('is_open', 2), undefined)
  assert.match(fieldValue('error_code', 'calendar_missing'), /交易日/)
  for (const [code, label] of Object.entries(qualityLabels)) {
    assert.equal(fieldValue('verification_status', code), label)
  }
  for (const key of ['code', 'market', 'name', 'summary', 'report_markdown', 'note', 'provider', 'id', 'tool']) {
    for (const text of ['000001', 'SH', 'verified', 'bullish', 'stock', 'manual', '看涨']) {
      assert.equal(fieldValue(key, text), undefined)
    }
  }
  for (const value of [null, undefined, 0, true, 'future_value', 'constructor', '__proto__', ['verified'], {status:'verified'}]) {
    assert.equal(fieldValue('status', value), undefined)
  }
})

test('unknown fields and protocol codes cannot inherit object properties', () => {
  for (const key of ['unfamiliar_column', 'constructor', 'toString', '__proto__', '<img src=x>']) {
    assert.equal(fieldLabel(key), '扩展字段（' + key + '）')
    assert.equal(fieldValue(key, 'verified'), undefined)
  }
  assert.equal(fieldLabel('自定义指标'), '自定义指标')
  assert.notEqual(fieldLabel('future_rate'), fieldLabel('future_count'))
  assert.equal(fieldLabel('turnover_change_pct_approx_unit'), '成交额变化幅度估算单位')
  assert.equal(fieldLabel('net_inflow_cny_approx'), '净流入估算')
  assert.equal(scopeLabel('portfolio.sync'), '同步持仓')
  for (const [code, title] of mcpScopeOptions) assert.equal(scopeLabel(code), title)
  assert.equal(scopeLabel('unknown.scope'), '其他权限')
  assert.equal(oauthErrorLabel('invalid_grant'), '授权无效或已失效')
  assert.equal(oauthErrorLabel('constructor'), '其他授权错误')
})

test('historical daily reports and secondary pages use specific labels, including nested fields', () => {
  const daily = [
    'hot_rankings', 'archive_note', 'limit_up_pool_count', 'broken_limit_up_count', 'touched_limit_up_count',
    'limit_up_ladder', 'limit_up_pool', 'broken_limit_up_pool', 'limit_down_pool',
    'ice_stock_prior_session_margin_balance_approx', 'ice_stock_prior_session_margin_net_repayment_approx',
    'ice_stock_margin_data_date', 'ice_stock_current_margin_balance', 'ashareapi',
    'open_board_count', 'seal_rate_pct', 'first_board_count', 'continuous_board_count',
    'max_consecutive_boards', 'change_amount_cny', 'excluded_count', 'limit_break_count',
    'non_st_limit_up_count', 'non_st_limit_down_count', 'non_st_seal_rate_pct', 'limit_scope', 'hot_lists',
    'turnover_change_cny_approx', 'turnover_change_pct_approx', 'sh_turnover_cny', 'sz_turnover_cny',
  ]
  const other = [
    'buy_top5', 'sell_top5', 'buy_top5_cny', 'sell_top5_cny', 'background_url', 'source_time',
    'volume_unit', 'daily_price_difference_cny', 'volume_shares', 'amount_change_pct',
  ]
  assert.equal(new Set([...daily, ...other]).size, 41)
  for (const key of [...daily, ...other, 'first_limit_up_time', 'seat_name', 'branch_name', 'items', 'stocks',
    'turnover_cny_unit', 'amount_cny_unit', 'net_inflow_cny_unit']) {
    assert.ok(Object.hasOwn(fields, key), key)
    assert.match(fieldLabel(key), /\p{Script=Han}/u)
    assert.doesNotMatch(fieldLabel(key), /其他字段|扩展字段/)
  }
  assert.equal(fieldValue('market_scope', 'CN:SSE-SZSE'), '沪深两市')
  assert.equal(fieldValue('market_scope', 'CN:SSE-SZSE-BSE'), '沪深京三市')
  assert.equal(fieldValue('scope', 'THS_881_SAMPLE'), '同花顺 881 样本')
})
