import type { MarketSession } from './marketSessions'

export function dotPrompt(session:MarketSession) {
  const closing=session==='post_market'
  const targets={
    dry_run:true, require_clean:true, min_completeness:0, min_verified:0,
    min_indices:session==='pre_market'?0:1, min_sectors:session==='pre_market'?0:1, min_closes:closing?1:0,
  }
  return [
    '只处理当前授权任务指定的交易日，使用北京时间 Asia/Shanghai，时段 report_type='+session+'。确认交易日和数据日期，休市或无法确认时停止。不得发布样例、补造来源、改写持仓或触发额外推送。',
    '先刷新工具目录。确认 FinanceDesk 的 publish_daily_report 支持 report 和以下全部顶层参数。缺少参数或权限时停止并报告，不得降级提交。',
    JSON.stringify(targets),
    '核对 report 子字段和 report.report_type 可选值。若缺少布尔测试标记 report.is_test、只支持旧式 daily_market 或不含指定时段，停止并刷新客户端工具，不能用旧类型代替指定时段。',
    '按工具 schema 构造 report，schema_version="1.0"，trade_date 为 YYYY-MM-DD，generated_at 为实际生成时间（带时区）。首版 base_version=null，修订限已获授权的最新正式版本，填写其版本号。测试必须 is_test=true，禁止将测试稿转为正式稿。',
    '完整提供 market_summary、market_indices、market_funds、sector_rankings、market_sentiment、portfolio_snapshot、tomorrow_watchlist、announcements、dragon_tiger_list、news、market_events、stock_daily、stock_research、risk_alerts、ai_analysis，并在 data_quality 中为各模块注明 status、source_ids。缺失数据使用正确的空对象或空数组，注明原因，不能以 0 代填。',
    'data_sources 逐项填写唯一 id、provider、tool、data_date、acquired_at（带时区）、status。partial 模块中只有确有依据的行可标 verification_status="verified"，同时填写 trade_date 及 source_ids，引用本模块声明的同日已核实来源。保留未核实记录的真实状态。',
    '指数填写 market 和六位字符串 code，板块填写 thscode（如 881155.TI），也可用唯一稳定的 series_id。涨跌幅统一用 pct_change，1.2 表示上涨 1.2%。成交额按元，market_scope 区分沪深两市和沪深京三市。涨跌家数用 up_count、down_count。',
    closing
      ? '逐行核实 stock_daily、portfolio_snapshot 的 market、code、close 和 price_basis="unadjusted"。收盘来源须于当日北京时间 15:00 起取得且不晚于实际生成和归档时间。OHLC 须完整，否则只填可核实的 close。成交量用 volume_shares 或 volume 与 volume_unit。'
      : '盘前或盘中不得将参考价、前收或最新成交价填作当日收盘价，min_closes 保持 0。',
    '先用 dry_run=true 预检。检查 success、projected_status、quality.targets、quality.preflight.zero_usable、quality.exclusions 和 warnings。未达标、数据冲突或缺少依据时停止，按字段和行号核对来源后重新预检，禁止放宽目标重试。',
    '只有在任务明确允许正式投递、目标日期时段和版本匹配且预检通过时，才可保持 report 和其余参数不变，将 dry_run 改为 false 提交一次。若重复、冲突或结果不确定，停止并核对归档。已有读取权限时可用 get_report_status 查询，不得自动追加修订。返回日期、时段、版本、状态、各项可用条数和待核对项。'
  ].join('\n')
}
