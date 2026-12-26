export const labels:Record<string,string>={
  market_summary:'市场总结',market_indices:'指数表现',market_funds:'资金流向',sector_rankings:'板块表现',
  market_sentiment:'市场情绪',portfolio_snapshot:'持仓快照',tomorrow_watchlist:'明日观察',announcements:'盘后公告',
  dragon_tiger_list:'龙虎榜',news:'资讯雷达',market_events:'事件日历',stock_daily:'个股行情',stock_research:'个股观点',
  risk_alerts:'风险提示',ai_analysis:'AI 复盘',data_sources:'数据来源'
}
export const qualityLabels:Record<string,string>={verified:'来源声明已核实',partial:'部分核实',pending:'尚未取得',unverified:'未核实',failed:'获取失败',not_applicable:'不适用'}
export const fields:Record<string,string>={
  code:'代码',market:'市场',name:'名称',title:'标题',type:'类型',date:'日期',trade_date:'交易日',published_at:'发布时间',
  direction:'观点方向',verification_mode:'验证模式',price_basis:'价格口径',conclusion:'核心结论',summary:'摘要',analysis:'分析',reason:'原因',trigger:'触发条件',invalidation:'失效条件',risk:'风险',
  close:'收盘价',open:'开盘价',high:'最高价',low:'最低价',pct_change:'涨跌幅 (%)',amount_cny:'成交额 (元)',
  quantity:'持仓数量',cost_cny:'成本 (元/股)',market_value_cny:'市值 (元)',daily_pnl_cny:'日盈亏 (元)',
  unrealized_pnl_cny:'浮动盈亏 (元)',net_buy_cny:'净买入 (元)',seats:'席位明细',url:'原文',
  change_pct:'涨跌幅（兼容字段，%）',price_change_ratio_pct:'价格涨跌幅（%）',price_change:'涨跌额',
  verification_status:'核验状态',source_ids:'来源编号',pct_change_unit:'涨跌幅单位',change_pct_unit:'涨跌幅单位',price_change_ratio_pct_unit:'价格涨跌幅单位',
  ticker:'行情代码',volume:'成交量',turnover:'成交额',last_price:'最新价',open_price:'开盘价',high_price:'最高价',low_price:'最低价',prev_price:'前收盘价',
  sector_name:'板块名称',rank:'排名',scope:'范围',stock_count:'股票数量',decline_count:'下跌家数',drop_5pct_count:'跌幅达 5% 家数',
  confirmed_at:'确认时间',confirmation_date:'确认日期',confirmed_date:'确认日期',unit:'单位',unit_cost:'单位成本',valuation_date:'估值日',
  cost_difference_cny:'成本差额（元）',static_change_cny:'静态变动（元）',basis:'计算口径',cost_price:'成本价',avg_cost:'平均成本',cost_basis:'成本口径',
  market_value:'市值',daily_pnl:'当日盈亏',unrealized_pnl:'浮动盈亏',unrealized_pnl_pct:'浮动盈亏率（%）',broker_reported_diluted_cost:'券商摊薄成本',
  target_date:'目标日期',ths_rank:'同花顺排名',eastmoney_rank:'东方财富排名',lhb_status:'龙虎榜状态',notice_date:'公告日期',observed_at:'观察时间',
  security_type:'证券类型',buy_amount:'买入额',sell_amount:'卖出额',net_amount:'净买入额',net_pct_of_turnover:'净买入占成交额（%）',
  turnover_pct:'换手率（%）',institution_net_amount:'机构净买入额',institution_net_pct_of_turnover:'机构净买入占成交额（%）',duplicate_disclosure_group:'重复披露组',
  start_date:'起始日期',end_date:'结束日期',range_days:'区间天数',buy_cny:'买入额（元）',sell_cny:'卖出额（元）',institution_net_cny:'机构净买入（元）',
  seat_amount_note:'席位金额说明',net_to_turnover_pct:'净额占成交额（%）',org_buy_count:'买入机构数',org_sell_count:'卖出机构数',range_note:'区间说明',
  level:'级别',discovered_at:'发现时间',event_date:'事件日期',is_open:'是否开市',token_id:'凭据编号',
  report_type:'报告时段',version:'版本',token_name:'投递凭据',saved_at:'入库时间',error_code:'错误码',is_test:'测试标记',thscode:'同花顺代码',series_id:'序列标识',turnover_cny:'成交额 (元)',market_scope:'市场范围',source:'投递方式',provider:'数据源',tool:'接口',data_date:'数据日期',acquired_at:'取得时间',status:'状态',note:'备注'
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
