import type { MarketSession } from './marketSessions'

export function sessionGoals(session:MarketSession) {
  const live=session!=='pre_market'
  return {min_completeness:1,min_verified:1,min_indices:live?1:0,min_sectors:live?1:0,min_closes:session==='post_market'?1:0}
}

export function dotPrompt(session:MarketSession) {
  const closing=session==='post_market'
  const targets={
    dry_run:true, require_clean:true,...sessionGoals(session),
  }
  return [
    'FinanceDesk v1.1.17 · 对照客户端实际工具协议。只有 daily_market 或缺少 dry_run、require_clean、is_test、任一质量目标时停止归档，继续交付聊天报告，列出缺项并提示重新授权及刷新工具。禁止用正式提交检测连接。',
    '只处理当前授权任务指定的交易日，使用北京时间 Asia/Shanghai，时段 report_type='+session+'。确认交易日和数据日期，休市或无法确认时停止。不得发布样例、补造来源、改写持仓或触发额外推送。',
    '先刷新工具目录。确认 FinanceDesk 的 publish_daily_report 支持 report 和以下全部顶层参数。缺少参数或权限时停止并报告，不得降级提交。',
    JSON.stringify(targets),
    '对照本站工具目录逐项核对 report 子字段、类型及 report.report_type 可选值。缺少字段、类型不匹配、缺少布尔标记 report.is_test、只支持旧式 daily_market 或不含指定时段时停止并报告差异，禁止删除参数或降级提交。不得用正式投递代替预检。',
    '逐行提供 trade_date、verification_status、source_ids。对股票与场内基金分开核对代码和类型，来源可选填 symbols（如 SZ000823 数组）、security_type（stock / fund / index）及 price_basis。必须有原始依据，无法证明的字段留空。基金净值不能代替交易收盘价。',
    '检查 quality.preflight.row_checks 的 first_row（从 1 开始），逐项核实并重新预检。如存在排除项、警告、目标未达或预检结果不是 dry_run=true，停止发布并报告原因。',
    '同一交易日仅复用本次实际取得且已核验的来源。不要把报告文字、截图、历史行情或其他日期的引用直接当成当天已核实行情，不得编造来源编号、时间、价格、核实状态或改标未复权。',
    '按工具 schema 构造 report，schema_version="1.0"，trade_date 为 YYYY-MM-DD，generated_at 为实际生成时间（带时区）。首版 base_version=null，修订限已获授权的最新正式版本，填写其版本号。测试必须 is_test=true，禁止将测试稿转为正式稿。',
    '严格预检须有实际来源和非空 market_summary.conclusion 或 ai_analysis.report_markdown，至少一个有实际内容的适用模块已核实，正文禁止用待补、暂无或 TODO 占位，空模块不能凑核实率，模块来源不得重复。来源编号、机构、工具不能填占位符。所有核实行须有有效来源，报价须注明真实未复权口径。',
    '完整提供 market_summary、market_indices、market_funds、sector_rankings、market_sentiment、portfolio_snapshot、tomorrow_watchlist、announcements、dragon_tiger_list、news、market_events、stock_daily、stock_research、risk_alerts、ai_analysis，并在 data_quality 中为各模块注明 status、source_ids。缺失数据使用正确的空对象或空数组，注明原因，不能以 0 代填。',
    'data_sources 逐项填写唯一 id、provider、tool、data_date、acquired_at（带时区）、status。partial 模块中只有确有依据的行可标 verification_status="verified"，同时填写 trade_date 及 source_ids，引用本模块声明的同日已核实来源。保留未核实记录的真实状态。',
    '指数填写 market 和六位字符串 code，板块填写 thscode（如 881155.TI），也可用唯一稳定的 series_id。涨跌幅统一用 pct_change，1.2 表示上涨 1.2%。成交额按元，market_scope 区分沪深两市和沪深京三市。涨跌家数用 up_count、down_count。',
    '逐模块列出已核实但为空的原因，区分零记录与未取到。逐行核对市场、代码、交易日、来源编号和 verification_status。仅真实来源支持时才声明 verified，不能通过删除失败行提高可用率。',
    closing
      ? '逐行核实 stock_daily、portfolio_snapshot 的 market、code、close 和 price_basis="unadjusted"。收盘来源须于当日北京时间 15:00 起取得且不晚于实际生成和归档时间。OHLC 须完整，否则只填可核实的 close。成交量用 volume_shares 或 volume 与 volume_unit。'
      : '盘前或盘中 stock_daily 的每条行情须核对 verification_status、trade_date、source_ids，部分核实模块不得省略三项。前收单独写入 previous_close，行日期为当日观察日期。不得将参考价、前收或最新成交价填作当日收盘价，min_closes 保持 0。',
    '当日行情核对北京时间的交易日、来源 data_date、acquired_at、报告生成时间。盘前和盘中也不得引用尚未获得的报价。龙虎榜逐行核对证券、trade_date、verification_status 和 source_ids。',
    '先用 dry_run=true 预检。检查 success、projected_status、quality.targets.rows、quality.preflight.zero_usable、quality.exclusions、quality.warnings。预检失败、回执不完整、未达标、出现警告或排除项时停止。列明每项可用条数和总条数，区分无样本、不适用和零可用。',
    '对照 quality.preflight.guidance，按排除项的 section、field、reason、indices、missing_indices 和 hint 列出缺失字段和核对步骤。接口行号从 0 开始，向用户显示时加 1。仅凭原始证据更正并重新预检，禁止放宽目标重试。',
    '只有在任务明确允许正式投递、目标日期时段和版本匹配且预检通过时，才可保持 report 和其余参数不变，将 dry_run 改为 false 提交一次。若重复、冲突或结果不确定，停止并核对归档。已有读取权限时可用 get_report_status 查询，不得自动追加修订。返回日期、时段、版本、状态、各项可用条数和待核对项。'
  ].join('\n')
}
