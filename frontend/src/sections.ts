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
  report_type:'报告时段',version:'版本',token_name:'投递凭据',saved_at:'入库时间',error_code:'错误码',is_test:'测试标记',thscode:'同花顺代码',series_id:'序列标识',turnover_cny:'成交额 (元)',market_scope:'市场范围',source:'投递方式',provider:'数据源',tool:'接口',data_date:'数据日期',acquired_at:'取得时间',status:'状态',note:'备注'
}
export const nav=[
  {group:'市场研究',items:[{id:'home',label:'市场总览'},{id:'review',label:'每日复盘'},{id:'sentiment',label:'市场情绪'},{id:'sectors',label:'板块追踪'},{id:'funds',label:'资金追踪'},{id:'dragon',label:'龙虎榜'}]},
  {group:'资讯与事件',items:[{id:'news',label:'资讯雷达'},{id:'announcements',label:'公告中心'},{id:'events',label:'事件日历'}]},
  {group:'投资研究',items:[{id:'portfolio',label:'我的持仓'},{id:'trades',label:'交易日志'},{id:'stock',label:'个股研究'},{id:'watch',label:'明日观察'},{id:'risk',label:'风险中心'}]},
  {group:'历史与系统',items:[{id:'history',label:'历史报告'},{id:'test',label:'测试归档'},{id:'period',label:'周报与月报'},{id:'verification',label:'观点验证'},{id:'backtest',label:'策略回测'},{id:'sources',label:'数据来源'},{id:'monitor',label:'系统健康'},{id:'system',label:'系统管理'}]}
]
export const pageSections:Record<string,string[]>={
  review:['market_summary','ai_analysis','market_indices','market_sentiment','sector_rankings','market_funds'],
  sentiment:['market_sentiment'],sectors:['sector_rankings'],funds:['market_funds'],dragon:['dragon_tiger_list'],
  news:['news'],announcements:['announcements'],events:['market_events'],portfolio:['portfolio_snapshot'],
  watch:['tomorrow_watchlist'],risk:['risk_alerts'],sources:['data_sources']
}
