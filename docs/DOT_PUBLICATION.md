# Dot 日报预检与发布

在「自动发布中心 → 已备稿定时发布 → Dot 自动发布模板与完整测试示例」选择时段，再复制模板到已有授权的 Dot 任务。此操作只复制文本，不会创建任务、连接行情源或发送通知。下方的 JSON 使用虚构数据，只供测试预检。网页手动导入和预约只接收其中的 `report` 对象，质量目标在页面上单独填写。预约只接受正式稿。

## v1.1.19 连接验收与旧任务迁移

在「系统管理 → MCP 服务」依次核对同一连接的四个阶段。只读授权只核对前两项。

1. 授权权限。核对已保存目标、实际授权范围和有效期。权限不足时，保留旧连接并按需重新授权。不要为了匹配工具数量授予无关权限。
2. 实际目录。先确认站点地址和 `/mcp` 路径，再在客户端刷新工具目录。只授予 `reports.write` 时仅返回一个投递工具符合预期。若该工具只有 `report` 参数或只接受 `daily_market`，请暂停归档，核对客户端和独立桥接版本。网页可以本地对照工具定义，无法直接读取客户端缓存。
3. 严格预检。刷新目录后重新预检，显式提供时段、测试标记、严格模式和五项目标。`quality.preflight.explicit_evidence` 非空时先核实行级证据，停止发布。开启完整协议保护后，服务端对正式投递额外检查逐行证据。旧协议提醒在严格预检后仍保留。
4. 正式投递。等待原任务按授权正常运行。只有严格预检后同一连接以完整协议取得 `created` 或 `updated` 正式回执才能通过。不要为验收额外提交。目录刷新、进程重启或再次预检后需按新一轮状态核对。连接验收无法证明两次请求的稿件完全一致，仍需核对单份回执与最新归档。

在「自动发布中心 → Dot 自动发布模板与完整测试示例 → 旧任务规则检查与迁移指引」按时段粘贴脱敏的归档规则。页面仅在内存比对，检查旧版引用、`daily_market` 回退、可选预检、质量目标和回执要求。请勿粘贴密钥、授权头、持仓或正文。自定义文案需人工确认。仅聊天任务保持原样，已获归档授权的任务请先保存旧规则，再仅替换相应归档段落，保留原执行时间、报告范围和聊天交付方式。升级站点不会更改外部任务。

## v1.1.19 严格修订、任务迁移与行情追溯与投递复核

每条行情记录的交易日、核实状态及来源编号都要有原始依据。来源编号必须属于对应模块，并指向本次取得的同日数据。分别绑定个股报价、基金交易价、净值与持仓数量。核对实际返回的证券范围、未复权口径和采集时间，不能直接复制整个模块的来源列表。预检结果中的 `first_row` 从 1 开始，原始 `indices` 从 0 开始。

在「系统管理 → MCP 服务」按授权核对已保存目标、原授权及最近访问。刷新令牌不会自动扩大权限。旧协议缺参警示按连接保留，严格预检、测试和重复提交不会清除。正常任务在同一连接使用完整协议、严格模式及适用的正阈值新增正式版本后，警示解除。保留原授权直到新授权验证完成，无需为清除提示进行额外投递。

投递成功后，保留原始回执中的 `success`、`status`、`dry_run`、`is_test`、`trade_date`、`report_type`、`version` 七项为 JSON。先比对预检目标，再使用已授权的 `get_report_status` 或模板下的「用精简回执核对正式入库」检查最新归档。网页仅按用户选定日期读取站内状态，不上传粘贴内容。仅在正式成功回执与最新 MCP 归档匹配时确认结果。测试、预检和重复提交均不计新增正式版本。若版本变化先查历史记录，禁止盲目重发。入库与消息送达分开核对。

## 客户端自检

三时段均先确认工具定义支持 `report`、`dry_run`、`require_clean` 和五项质量目标，确认 `report.is_test` 及 `report.report_type`。发现旧版定义时停止归档，交付聊天报告并列出缺项。核对实际授权、刷新工具，再以相同目标预检。禁止用正式提交探测连接。严格预检拒绝只有待补、暂无或 TODO 的正文，空模块不能提高核实率。现有定时任务不会随站点版本变化。

## v1.1.9 预检要求

先以 `dry_run=true` 和正式任务相同的质量目标预检。检查 `success`、`projected_status`、`quality.targets.rows`、`quality.preflight.zero_usable`、`quality.warnings` 和 `quality.exclusions`。若回执不全、预检失败、未达标、有警告或排除项，模板要求停止投递，结合 `quality.preflight.guidance` 列出缺失字段与原始行号。接口行号从 0 开始，页面从 1 开始。仅凭原始证据修正后重新预检，保留原有质量目标。已有外部任务不会被升级自动替换。

## 三时段设置

按北京时间和已核实的交易日执行。先在客户端刷新工具目录，检查 `publish_daily_report` 的参数及 `reports.write` 权限。若目录仍只有旧版参数，应先核对网关版本并重新连接，禁止删除目标参数后重试。

请同时检查 `report` 子字段。只有 `daily_market` 的旧客户端不能指定三时段，缺少 `report.is_test` 布尔标记时禁止试投。核对目录并刷新客户端后再预检。在「自动发布中心」对照实际入库、站内预约和最近版本质量。只读诊断无法替代客户端任务执行记录，也不会变更外部任务或订阅。

| 时段 | report_type | 指数最低可用率 | 板块最低可用率 | 收盘价最低可用率 |
| --- | --- | ---: | ---: | ---: |
| 09:00 盘前简报 | pre_market | 0 | 0 | 0 |
| 10:00 开盘分析 | intraday | 1 | 1 | 0 |
| 20:30 盘后复盘 | post_market | 1 | 1 | 1 |

v1.1.12 的复制模板和预约自动目标还要求完整度和核实率各至少 1%，严格预检需要实际来源和非空市场结论或 AI 正文。表中数值是复制模板的建议百分比。盘前无当日行情时，应明确标记尚未取得或确实不适用的模块。原有 `daily_market` 仍指盘后。各工具的默认目标均为 0，表示该项不限制。所有目标都在 `report` 外，与 `dry_run` 同级，取 0 至 100 的整数。

- `min_completeness`、`min_verified` 分别考察适用模块中有内容、声明为已核实的比例。空内容也可能声明为已核实，如当日确无公告。请复核 `quality.targets.verified_empty`。
- `min_indices` 和 `min_sectors` 分别按指数和板块可统计行数计算。`min_closes` 按盘后个股行情与持仓快照中不重复的证券计算，同一证券的报价相冲突时不可用。
- 正目标要求有实际记录。无数据、不适用或盘前和开盘分析设置正收盘价目标都无法通过。以原始条数判定，2 条可用、总共 3 条无法达到 67%。
- 复制模板使用 `require_clean=true`。即使百分比达标，只要有字段警告或排除项也会停止。工具仍默认使用提示模式，数据目标独立生效。

## 一份可预检的完整工具参数

请保留 `dry_run=true`、`report.is_test=true`。本地交易日历中需已确认示例日期开市。示例演示了 15 个模块、3 个部分核实模块的逐行依据，以及同一证券在行情和持仓中出现两次只统计一次。示例中的来源和状态均用于模拟，禁止将样例值复制进真实报告。

```json
{
  "dry_run": true,
  "require_clean": true,
  "min_completeness": 100,
  "min_verified": 80,
  "min_indices": 100,
  "min_sectors": 100,
  "min_closes": 100,
  "report": {
    "schema_version": "1.0",
    "report_type": "post_market",
    "trade_date": "2026-01-05",
    "timezone": "Asia/Shanghai",
    "generated_at": "2026-01-05T20:30:00+08:00",
    "base_version": null,
    "is_test": true,
    "market_summary": {"conclusion": "虚构样例，仅用于测试预检。"},
    "market_indices": [{"market": "SH", "code": "000001", "name": "示例指数", "pct_change": 1.2, "verification_status": "verified", "trade_date": "2026-01-05", "source_ids": ["demo"]}],
    "market_funds": {"market_scope": "沪深两市", "turnover_cny": 12345000000, "net_inflow_cny": -12345, "net_inflow_method": "demo_net_flow"},
    "sector_rankings": [{"thscode": "881155.TI", "name": "示例行业", "pct_change": -0.7, "verification_status": "verified", "trade_date": "2026-01-05", "source_ids": ["demo"]}],
    "market_sentiment": {"up_count": 2146, "down_count": 3251},
    "portfolio_snapshot": [{"market": "SZ", "code": "000823", "name": "示例证券", "verification_status": "verified", "trade_date": "2026-01-05", "source_ids": ["demo"], "price_basis": "unadjusted", "close": "12.30", "quantity": 100}],
    "tomorrow_watchlist": [{"type": "stock", "market": "SZ", "code": "000823", "name": "示例证券", "condition": "观察下一交易日公告。"}],
    "announcements": [{"market": "SZ", "code": "000823", "name": "示例证券", "title": "示例公告"}],
    "dragon_tiger_list": [{"market": "SZ", "code": "000823", "name": "示例证券", "reason": "示例上榜原因"}],
    "news": [{"title": "示例资讯"}],
    "market_events": [{"title": "示例事件"}],
    "stock_daily": [{"market": "SZ", "code": "000823", "name": "示例证券", "verification_status": "verified", "trade_date": "2026-01-05", "source_ids": ["demo"], "price_basis": "unadjusted", "close": "12.30", "open": "12.10", "high": "12.80", "low": "11.90", "volume": 2500, "volume_unit": "股"}],
    "stock_research": [{"market": "SZ", "code": "000823", "name": "示例证券", "summary": "模拟研究摘要。"}],
    "risk_alerts": [{"market": "SZ", "code": "000823", "name": "示例证券", "description": "示例风险提示。"}],
    "ai_analysis": {"summary": "虚构测试数据。", "report_markdown": "## 模拟复盘\n\n仅测试排版与字段。"},
    "data_sources": [{"id": "demo", "provider": "本地模拟数据", "tool": "demo_fixture", "data_date": "2026-01-05", "acquired_at": "2026-01-05T15:35:00+08:00", "status": "verified"}],
    "data_quality": {
      "market_summary": {"status": "verified", "source_ids": ["demo"]},
      "market_indices": {"status": "partial", "source_ids": ["demo"]},
      "market_funds": {"status": "verified", "source_ids": ["demo"]},
      "sector_rankings": {"status": "partial", "source_ids": ["demo"]},
      "market_sentiment": {"status": "verified", "source_ids": ["demo"]},
      "portfolio_snapshot": {"status": "verified", "source_ids": ["demo"]},
      "tomorrow_watchlist": {"status": "verified", "source_ids": ["demo"]},
      "announcements": {"status": "verified", "source_ids": ["demo"]},
      "dragon_tiger_list": {"status": "verified", "source_ids": ["demo"]},
      "news": {"status": "verified", "source_ids": ["demo"]},
      "market_events": {"status": "verified", "source_ids": ["demo"]},
      "stock_daily": {"status": "partial", "source_ids": ["demo"]},
      "stock_research": {"status": "verified", "source_ids": ["demo"]},
      "risk_alerts": {"status": "verified", "source_ids": ["demo"]},
      "ai_analysis": {"status": "verified", "source_ids": ["demo"]}
    }
  }
}
```

## 处理预检结果

1. 核对交易日、时段、测试标记、预期版本及 `success`。首份报告的 `base_version` 为空，修订须填最新版本号。预检不会创建版本、提交日志或通知。遇到 `duplicate` 时先核对已有归档。
2. `quality_target_missed` 时查看 `quality.targets.rows` 的实际可用数、总数、门槛和失败原因，结合 `quality.preflight.guidance` 补齐依据。模块目标另看 `completeness.gaps` 和 `verified.gaps`。无记录时可用率为 null。有记录但没有一条可用时检查 `quality.preflight.zero_usable`。
3. `quality_review_required` 时按 `quality.exclusions` 的模块、字段、原因、提示定位。同一行可能有多个问题。MCP 返回每组前 20 个从 0 开始的索引和总数，网页展示的行号从 1 开始。
4. 只依据原始记录修订。重新预检通过且任务已获正式发布授权后，才可把实际正式稿的 `dry_run` 改为 false，保留内容、目标和严格模式。若结果不确定，先核对归档，勿盲目重复投递。

| 问题 | 核对方式 |
| --- | --- |
| 指数或板块不可用 | 指数填市场与六位字符串代码，板块填有效的 `thscode`，也可填稳定唯一的 `series_id`。涨跌幅用 `pct_change` 百分数，1.2 表示上涨 1.2%，同义字段不能冲突。 |
| 来源或日期缺失 | 部分核实模块中，可统计行须有 `verification_status=verified`、同日 `trade_date` 及非空无重复的 `source_ids`。每个来源须在该模块声明且同日已核实。缺乏依据时保留原状态。 |
| 收盘价、成交量或时点异常 | 仅使用当日北京时间 15:00 起至实际生成时取得的未复权报价。生成不得晚于归档。若只核实收盘价，勿推算其他价格。成交量用 `volume_shares` 或带明确 `volume_unit` 的 `volume`。与补录行情冲突时复核双方原始来源。 |
| 资金和情绪不可用 | 确认市场范围、人民币元口径、净流入口径标识和非负整数涨跌家数，避免混合不同交易所范围。 |
| 历史报告需要补全 | 在「历史报告 → 复检 → 质量明细 → 修订或补全此报告」下载含原文的修订底稿并妥善保管。核实后更新实际生成时间，预览变更并明确确认。系统将保留原版并按订阅通知。若基版、质量结果或预约状态变化，请重新核对。缺失首版请走自动发布中心的缺报补录。 |
