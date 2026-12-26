import { sessions } from './marketSessions.ts'
import { archiveStamp } from './time.ts'
import { directionLabels, timingLabels, scoreLabels } from './observations.ts'
import { submitLabels, rejectionHints } from './publications.ts'

export const labels:Record<string,string>={
  market_summary:'市场总结',market_indices:'指数表现',market_funds:'资金流向',sector_rankings:'板块表现',
  market_sentiment:'市场情绪',portfolio_snapshot:'持仓快照',tomorrow_watchlist:'明日观察',announcements:'盘后公告',
  dragon_tiger_list:'龙虎榜',news:'资讯雷达',market_events:'事件日历',stock_daily:'个股行情',stock_research:'个股观点',
  risk_alerts:'风险提示',ai_analysis:'AI 复盘',data_sources:'数据来源'
}
export const qualityLabels:Record<string,string>={verified:'来源声明已核实',partial:'部分核实',pending:'尚未取得',unverified:'未核实',failed:'获取失败',not_applicable:'不适用'}

// Display text only. Amounts and percentages carry their units on the formatted value.
export const fields: Record<string, string> = {
  ...labels,
  id:'编号', code:'代码', market:'市场', name:'名称', title:'标题', type:'类型', date:'日期',
  calendar:'交易日历', trade_date:'交易日', published_at:'发布时间', generated_at:'生成时间', saved_at:'入库时间',
  created_at:'创建时间', updated_at:'更新时间', timezone:'时区', as_of:'截至日期', session:'报告时段',
  report_type:'报告时段', report_date:'报告日期', version:'版本', report_version:'报告版本',
  schema_version:'格式版本', base_version:'基础版本', is_test:'测试标记', data_quality:'数据质量',
  status:'状态', verification_status:'核验状态', quality:'核实情况', source_ids:'来源编号',
  source_id:'来源编号', source:'来源', provider:'数据源', tool:'接口', data_date:'数据日期',
  acquired_at:'取得时间', confirmed_at:'确认时间', confirmation_date:'确认日期', confirmed_date:'确认日期',
  token_id:'凭据编号', token_name:'投递凭据', error_code:'错误码', warning_code:'警告码',
  start_date:'起始日期', end_date:'结束日期', range_days:'区间天数', unit:'单位', basis:'计算口径',
  scope:'范围', note:'备注', url:'原文', source_url:'来源链接', report_url:'报告链接',

  archive_note:'归档说明', background_url:'背景资料链接', source_time:'来源时间', source_name:'来源名称',
  source_type:'来源类型', link:'链接', href:'链接', published_time:'发布时间', time:'时间',
  items:'条目', rows:'记录', data:'数据', count:'数量', total:'合计', details:'详情', value:'数值',
  label:'名称', method:'统计口径', as_of_date:'截至日期', remarks:'备注', codes:'代码列表',

  // Articles, research and events
  report_markdown:'复盘正文', markdown:'正文', content_markdown:'正文', analysis_markdown:'分析正文',
  body_markdown:'正文', report_md:'报告正文', report_title:'报告标题', abstract:'摘要', text:'正文',
  report:'报告', body:'正文', content:'正文', conclusion:'核心结论', summary:'摘要', analysis:'分析',
  overview:'概览', headline:'要闻', highlights:'要点', key_points:'要点', commentary:'点评', reason:'原因',
  description:'说明', evidence:'依据', facts:'事实', assumptions:'假设', recommendations:'建议',
  sentiment:'情绪', impact:'影响', impact_level:'影响程度', event:'事件', event_type:'事件类型',
  event_date:'事件日期', notice_date:'公告日期', category:'分类', related_stocks:'相关个股',
  related_sectors:'相关板块', is_open:'是否开市', level:'级别', risk:'风险', risks:'风险提示',
  risk_level:'风险等级', risk_type:'风险类型', discovered_at:'发现时间', observed_at:'观察时间',
  direction:'观点方向', verification_mode:'验证模式', trigger:'触发条件', trigger_condition:'触发条件',
  invalidation:'失效条件', invalidation_condition:'失效条件', condition:'条件', field:'指标', op:'比较方式',
  within_days:'有效交易日数', cancel_price:'失效价', support:'支撑位', resistance:'阻力位',
  base_close:'基准收盘价', event_close:'事件日收盘价', target_date:'目标日期', target_close:'目标收盘价', direction_result:'方向验证结果',
  timing:'归档时点', observed_return_pct:'观察期收益率', return_pct:'收益率', action:'操作', signal:'信号',

  // Quotes, market breadth and fund flows
  ticker:'行情代码', thscode:'同花顺代码', series_id:'序列标识', symbol:'证券标识',
  index_code:'指数代码', index_name:'指数名称', sector:'板块', sector_code:'板块代码',
  sector_name:'板块名称', stock_code:'股票代码', stock_name:'股票名称', industry:'行业',
  rank:'排名', leader:'领涨股', leaders:'领涨股', market_scope:'市场范围', is_st:'是否为 ST 股票',
  close:'收盘价', closes:'收盘价', open:'开盘价', high:'最高价', low:'最低价', price:'价格',
  last_price:'最新价', open_price:'开盘价', high_price:'最高价', low_price:'最低价', close_price:'收盘价',
  prev_price:'前收盘价', prev_close:'前收盘价', pre_close:'前收盘价', price_basis:'价格口径',
  pct_change:'涨跌幅', change_pct:'涨跌幅（兼容字段）', price_change_ratio_pct:'价格涨跌幅',
  pct_change_unit:'涨跌幅单位', change_pct_unit:'涨跌幅单位', price_change_ratio_pct_unit:'价格涨跌幅单位',
  change:'变动', price_change:'涨跌额', amplitude_pct:'振幅', median_change_pct:'涨跌幅中位数',
  volume_unit:'成交量单位', volume_shares:'成交股数', amount_change_pct:'成交额变化幅度',
  turnover_unit:'成交额单位', turnover_cny_unit:'成交额单位', amount_cny_unit:'成交额单位',
  net_inflow_cny_unit:'净流入单位', sh_turnover_cny:'沪市成交额', sz_turnover_cny:'深市成交额',
  bj_turnover_cny:'北交所成交额', turnover_change_cny:'成交额变化', change_amount_cny:'成交额变化',
  turnover_change_cny_approx:'成交额变化估算', turnover_change_pct_approx:'成交额变化幅度估算',
  volume:'成交量', volume_ratio:'量比', amount:'成交额', amount_cny:'成交额', turnover:'成交额',
  turnover_cny:'成交额', turnover_pct:'换手率', turnover_rate_pct:'换手率', turnover_change_pct:'成交额变化幅度',
  turnover_sh_sz:'沪深成交额', turnover_sh_sz_cny:'沪深成交额', turnover_sh_sz_change_pct:'沪深成交额变化幅度',
  turnover_sh_sz_bj:'沪深京成交额', turnover_sh_sz_bj_cny:'沪深京成交额', turnover_sh_sz_bj_change_pct:'沪深京成交额变化幅度',
  net_inflow_cny:'净流入', net_inflow:'净流入', net_inflow_method:'净流入口径', main_net_inflow_cny:'主力净流入',
  stock_count:'股票数量', up_count:'上涨家数', advance_count:'上涨家数', down_count:'下跌家数',
  decline_count:'下跌家数', flat_count:'平盘家数', unchanged_count:'平盘家数', breadth:'市场广度',
  drop_5pct_count:'跌幅达 5% 家数', rise_5pct_count:'涨幅达 5% 家数', limit_up_count:'涨停家数',
  limit_down_count:'跌停家数', limit_up:'涨停', limit_down:'跌停', broken_limit_count:'炸板家数',
  broken_limit_rate_pct:'炸板率', break_rate_pct:'炸板率', limit_up_break_pct:'炸板率', max_streak:'最高连板数',

  // Historical sentiment, stock pools and nested rankings
  excluded_count:'排除统计家数', limit_break_count:'炸板家数', broken_limit_up_count:'炸板家数',
  open_board_count:'开板家数', touched_limit_up_count:'触及涨停家数', limit_up_pool_count:'涨停池家数',
  limit_down_pool_count:'跌停池家数', non_st_limit_up_count:'非 ST 涨停家数',
  non_st_limit_down_count:'非 ST 跌停家数', non_st_seal_rate_pct:'非 ST 封板率', seal_rate_pct:'封板率',
  first_board_count:'首板家数', continuous_board_count:'连板家数', max_consecutive_boards:'最高连板高度',
  limit_scope:'涨跌停统计口径', limit_up_ladder:'涨停梯队', limit_up_pool:'涨停池',
  broken_limit_up_pool:'炸板池', limit_down_pool:'跌停池', consecutive_boards:'连板数', board_count:'涨停板数',
  first_limit_up_time:'首次涨停时间', last_limit_up_time:'最后涨停时间', limit_up_reason:'涨停原因',
  hot_rankings:'热度排行', hot_lists:'热门榜单', rank_change:'排名变化', stocks:'股票列表', sectors:'板块列表',
  ths:'同花顺', eastmoney:'东方财富', ashareapi:'A 股行情接口', hot_stocks:'热门股票', hot_sectors:'热门板块',
  ice_stock_prior_session_margin_balance_approx:'个股前一交易日融资余额估算',
  ice_stock_prior_session_margin_net_repayment_approx:'个股前一交易日融资净偿还额估算',
  ice_stock_margin_data_date:'个股融资数据日期', ice_stock_current_margin_balance:'个股当日融资余额',
  margin_balance_cny:'融资余额', margin_net_repayment_cny:'融资净偿还额', margin_data_date:'融资数据日期',

  // Portfolio and ledger
  asset_type:'资产类型', security_type:'证券类型', positions:'持仓', position_count:'持仓数量',
  quantity:'持仓数量', share_count:'股数', available_qty:'可用数量', archive_quantity:'归档数量', ledger_quantity:'账本数量',
  quantity_difference:'数量差异', entry_count:'记录数', ending_quantity:'期末持仓数量',
  cost_cny:'成本', cost_price:'成本价', unit_cost:'单位成本', cost_basis:'成本口径', avg_cost:'平均成本',
  average_cost_cny:'平均成本', net_unit_cost_cny:'摊薄成本', broker_reported_diluted_cost:'券商摊薄成本',
  daily_price_difference_cny:'当日价差', cost_difference_cny:'成本差额', static_change_cny:'静态变动', valuation_date:'估值日', valuation_coverage:'估值覆盖情况',
  market_value:'市值', market_value_cny:'市值', daily_pnl:'当日盈亏', daily_pnl_cny:'当日盈亏',
  unrealized_pnl:'浮动盈亏', unrealized_pnl_cny:'浮动盈亏', unrealized_pnl_pct:'浮动盈亏率', realized_pnl:'已实现盈亏',
  realized_pnl_cny:'已实现盈亏', realized_return_pct:'已实现收益率', total_pnl_cny:'总盈亏', total_return_pct:'总收益率',
  cycle_realized_cny:'本轮已实现盈亏', net_spread_cny:'净价差', weight_pct:'持仓占比', drawdown_pct:'回撤幅度',
  price_status:'价格状态', price_source:'价格来源', side:'买卖方向', trade_time:'成交时间',
  unit_price_cny:'成交单价', price_cny:'价格', fee_cny:'费用', fees_cny:'费用合计',

  // Period reports and backtests
  period_sum_cny:'区间合计', observed_sum_cny:'已观察合计', period_return_pct:'区间收益率',
  positive_days:'上涨天数', negative_days:'下跌天数', stock_day_count:'股票日记录数', mean_change_pct:'平均涨跌幅',
  allocation_pct:'配置比例', top_one_pct:'第一大持仓占比', top_three_pct:'前三大持仓占比',
  hit_rate_pct:'命中率', win_rate_pct:'胜率', max_drawdown_pct:'最大回撤', contribution_pct:'收益贡献',
  signal_basis:'信号价格口径', bar_count:'行情记录数', fill_count:'成交笔数', blocked_count:'受阻笔数',

  // Dragon and Tiger List
  ths_rank:'同花顺排名', eastmoney_rank:'东方财富排名', lhb_status:'龙虎榜状态', seats:'席位明细',
  buy_top5:'买入前五席位', sell_top5:'卖出前五席位', buy_top5_cny:'前五席位买入额', sell_top5_cny:'前五席位卖出额',
  seat:'席位', branch:'营业部', branch_name:'营业部名称', seat_type:'席位类型', institution:'机构',
  buy_amount_cny:'买入额', sell_amount_cny:'卖出额', net_amount_cny:'净买入额',
  buy_one_concentration_pct:'买一集中度', sell_one_concentration_pct:'卖一集中度',
  seat_amount_unit:'席位金额单位', institution_note:'机构说明',
  seat_name:'席位名称', seat_amount_note:'席位金额说明', range_note:'区间说明',
  buy_amount:'买入额', sell_amount:'卖出额', net_amount:'净买入额', net_pct_of_turnover:'净买入占成交额',
  buy_cny:'买入额', sell_cny:'卖出额', net_buy_cny:'净买入', net_to_turnover_pct:'净额占成交额',
  institution_net_amount:'机构净买入额', institution_net_cny:'机构净买入', institution_net_pct_of_turnover:'机构净买入占成交额',
  org_buy_count:'买入机构数', org_sell_count:'卖出机构数', duplicate_disclosure_group:'重复披露组',
}

const reportTypes = { ...Object.fromEntries(sessions.map(s => [s.id, s.title])), daily_market:'盘后复盘（旧版）' }
const securities = { stock:'股票', etf:'ETF', fund:'基金', index:'指数', bond:'债券' }
const severity = { high:'高', medium:'中', low:'低', critical:'严重', warning:'警告', info:'提示' }
const priceBasis = { unadjusted:'未复权', adjusted:'已复权', qfq:'前复权', hfq:'后复权' }
const percentUnit = { percent:'百分比' }
const enumLabels: Record<string, Record<string, string>> = {
  verification_status:qualityLabels, quality:qualityLabels, error_code:rejectionHints,
  status:{
    ...qualityLabels, ...submitLabels, preview:'预览', saved:'已保存', success:'成功', running:'进行中',
    waiting:'等待中', triggered:'已触发', expired:'已过期', cancelled:'已取消', unsupported:'暂不支持',
  },
  report_type:reportTypes, session:reportTypes, asset_type:securities, security_type:securities,
  type:{ ...securities, stock:'个股', sector:'板块', event:'事件', announcement:'公告', news:'资讯' },
  direction:directionLabels, timing:timingLabels, direction_result:scoreLabels,
  verification_mode:{ conditional:'有条件', unconditional:'无条件' },
  price_basis:priceBasis, signal_basis:priceBasis,
  price_status:{ verified:'已核实', unavailable:'暂无报价', conflict:'报价冲突' },
  price_source:{ report:'日报', supplement:'补充行情' },
  unit:percentUnit, pct_change_unit:percentUnit, change_pct_unit:percentUnit, price_change_ratio_pct_unit:percentUnit,
  market_scope:{
    SH_SZ:'沪深两市', 'CN:SSE-SZSE':'沪深两市', SH_SZ_BJ:'沪深京三市', 'CN:SSE-SZSE-BSE':'沪深京三市',
    'a-share':'A 股',
  },
  scope:{ THS_881_SAMPLE:'同花顺 881 样本' },
  volume_unit:{ shares:'股', units:'份', lots:'手' }, volume_shares_unit:{ shares:'股', units:'份' },
  seat_amount_unit:{ CNY:'元', cny:'元', yuan:'元' },
  cost_basis:{ broker_reported_diluted_cost:'券商摊薄成本' },
  source:{ mcp:'MCP 投递', manual:'网页导入', scheduled:'站内定时', unknown:'未知来源', ledger:'交易账本', report:'日报快照', synced:'同步快照', provided:'外部提供' },
  field:{ close:'收盘价' }, op:{ gte:'大于或等于', lte:'小于或等于' }, side:{ opening:'期初', buy:'买入', sell:'卖出' },
  level:severity, risk_level:severity, impact_level:severity,
  sentiment:{ positive:'正面', negative:'负面', neutral:'中性' },
}

// Preserve the original identifier for new provider fields, including on touch screens.
export function fieldLabel(key:string):string {
  if (Object.hasOwn(fields, key)) return fields[key]
  if (/\p{Script=Han}/u.test(key)) return key
  const extension = /^(.+)_(unit|approx)$/.exec(key)
  if (extension && Object.hasOwn(fields, extension[1])) {
    return fields[extension[1]] + (extension[2] === 'unit' ? '单位' : '估算')
  }
  return key.trim() ? '扩展字段（' + key + '）' : '未命名字段'
}

// Quality diagnostics use dotted paths and slash-separated aliases. The UI also
// shows the full protocol path, including aliases that share a display name.
export function qualityFieldLabel(path:string):string {
  const names = path.split('/').map(part => part.trim().split('.').map(fieldLabel).join(' · '))
  return [...new Set(names)].join(' / ')
}

// Don't translate user text or identifiers just because they look like an enum.
export function fieldValue(key:string, value:unknown):string | undefined {
  if (value === 0 || value === 1 || typeof value === 'boolean') {
    if (key === 'is_open') return value ? '开市' : '休市'
    if (key === 'is_test') return value ? '测试' : '正式'
  }
  if (typeof value !== 'string') return undefined
  if (/^(?:published|generated|saved|created|updated|acquired|confirmed|discovered|observed)_at$/.test(key)) return archiveStamp(value)
  if (!Object.hasOwn(enumLabels, key)) return undefined
  const values = enumLabels[key]
  return Object.hasOwn(values, value) ? values[value] : undefined
}

export const nav=[
  {group:'市场研究',items:[{id:'home',label:'市场总览'},{id:'review',label:'每日复盘'},{id:'sentiment',label:'市场情绪'},{id:'sectors',label:'板块追踪'},{id:'funds',label:'资金追踪'},{id:'dragon',label:'龙虎榜'}]},
  {group:'资讯与事件',items:[{id:'news',label:'资讯雷达'},{id:'announcements',label:'公告中心'},{id:'events',label:'事件日历'}]},
  {group:'投资研究',items:[{id:'portfolio',label:'我的持仓'},{id:'trades',label:'交易日志'},{id:'stock',label:'个股研究'},{id:'watch',label:'明日观察'},{id:'risk',label:'风险中心'}]},
  {group:'历史与系统',items:[{id:'publications',label:'自动发布中心'},{id:'history',label:'历史报告'},{id:'governance',label:'数据治理'},{id:'test',label:'测试归档'},{id:'period',label:'周报与月报'},{id:'verification',label:'观点验证'},{id:'backtest',label:'策略回测'},{id:'sources',label:'数据来源'},{id:'monitor',label:'系统健康'},{id:'system',label:'系统管理'}]}
]
export const pageSections:Record<string,string[]>={
  review:['market_summary','ai_analysis','market_indices','market_sentiment','sector_rankings','market_funds'],
  sentiment:['market_sentiment'],sectors:['sector_rankings'],funds:['market_funds'],dragon:['dragon_tiger_list'],
  news:['news'],announcements:['announcements'],events:['market_events'],portfolio:['portfolio_snapshot'],
  watch:['tomorrow_watchlist'],risk:['risk_alerts'],sources:['data_sources']
}
