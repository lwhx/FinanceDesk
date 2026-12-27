# FinanceDesk 双向 MCP 与持仓同步

原来的 `publish_daily_report` 继续支持盘前、盘中、盘后、预检、测试分区和版本去重。新版本允许经授权的客户端读取正式归档和持仓，也能在核对差异后保存一份新的持仓快照。服务不会连接券商、代客下单、自动抓取行情或修改定时任务。

新版投递支持可选的严格校验。预检及正式提交均可在工具参数顶层传入 `require_clean=true`，按 [预检回执说明](V1_1_4.md#mcp-投递) 核对缺失项和排除原因。
从 v1.1.6 开始，投递时可同时传入 `min_completeness` 和 `min_verified`。两者都是顶层整数百分比，默认为 0。请在预检和提交中使用相同目标，详见 [投递质量目标和行情任务](V1_1_6.md)。

v1.1.7 增加同级参数 `min_indices`、`min_sectors`、`min_closes`，分别约束指数、板块与盘后收盘价可用率。均默认为 0。正目标需要实际数据，盘前和盘中请将收盘价目标设为 0。完整示例见 [Dot 三时段模板](DOT_PUBLICATION.md)。

v1.1.9 在升级验收中核对 20 个工具的参数和权限，并检查投递接口全部 24 个 report 子字段、嵌套类型、格式和必填标记。在「MCP 服务」可对照客户端提供的参数名称。仅有参数名时，仍需从客户端实际工具定义确认类型及权限。OAuth 续期记录分别显示授权上限、最近一次访问的权限及检查时仍有效的令牌分组。工具匹配按单个令牌计算，升级前没有记录的权限须等下次访问才能判断。

v1.1.8 的「系统管理 → MCP 服务」读取本站实际注册的工具定义，支持核对 `publish_daily_report` 顶层参数、`report` 子字段、`report.report_type` 枚举和布尔测试标记。比对只需输入名称，无需提供令牌和报告。未填写的项保留为待核对。客户端缺少参数时核对地址和工具缓存，缺少工具时再核对授权。原有 20 项工具及权限保持不变。

## 从 v0.3.0 或 v0.4.0 升级

1. 按[升级指南](RELEASE.md)备份数据库、主密钥和原镜像。保持原 Compose 配置、挂载和 `FINANCEDESK_MASTER_KEY`。没有新增必填环境变量。
2. 使用默认 `latest` 镜像时，在部署目录运行 `docker compose pull app` 和 `docker compose up -d app`。如已固定镜像，先核对是否指向包含本次更新的版本。启动时升级至 `0018_oauth_access_scope`。0011 原库创建 `.pre-0012-*.bak`，0012 原库创建 `.pre-0013-*.bak`。回退需配套恢复旧镜像和升级前数据库。
3. v0.3.0 的投递授权仍只可投递，v0.4.0 的 Bearer、OAuth 和刷新令牌保留原范围。只需原有功能时，到这里即可。独立 MCP 服务与后端应一起升级，静态 Bearer 模式仍限投递。
4. 需要新工具时，进入「系统管理 → MCP 服务」。ChatGPT Pro 用户在已启用的 OAuth 面板勾选权限，输入管理员密码并点击「保存默认权限」。保留原 Client ID 和密钥，在 ChatGPT 重新授权并刷新工具列表。**不要点「保存并重置密钥」**，该操作会撤销所有 OAuth 授权。新连接实际请求的范围以授权页为准，如范围不符请取消。已授权范围可在「OAuth 续期记录」核对、单独撤销。参见 [OAuth 指南](CHATGPT_OAUTH.md)。
5. v1.1.12 可在「管理」中原地调整 Bearer 权限和到期时间、暂停或恢复，详见[操作与升级说明](V1_1_12.md)。需要更换密钥时可创建新令牌，在核对客户端连接后吊销不再使用的旧令牌。默认网关和独立动态网关均按每次请求校验工具列表及调用权限，Web Cookie 不授予 MCP 权限。

## 工具与权限

| 权限 | 可见工具 | 范围 |
| --- | --- | --- |
| `reports.write` | `publish_daily_report` | 原有日报投递与预检 |
| `reports.read` | `get_report_status` | 正式版本和指定日期缺少的时段 |
| `reports.read` | `get_daily_report` | 指定日期、版本、时段或模块的正式报告 |
| `reports.read` | `get_data_quality` | 可读模块的状态、条数、统计和警告 |
| `reports.read` | `get_system_health` | 版本、数据库可读状态和最近正式报告日期 |
| `reports.read` | `get_trading_calendar` | 已录入的交易日历，缺失日期为未知 |
| `research.read` | `get_stock_research` | 各日最新正式版本的个股研究 |
| `research.read` | `get_pending_observations` | 存在未到期或资料不足结果的股票观点 |
| `research.read` | `get_observation_results` | 首次正式观点在 1、3、5、10、20 个交易日的验证 |
| `research.read` | `get_research_performance` | 分方向与持有期的条件和无条件观点统计 |
| `market.read` | `get_price_history` | 查询补充日线 |
| `market.read` + `research.read` | `get_market_data_gaps` | 查询观点验证需要的交易日历、收盘价缺口 |
| `market.sync` | `sync_market_data` | 预览或保存[已核实日历与未复权日线](V1.md) |
| `market.read` + `research.read` | `get_market_backfill_plan` | 多证券逐日缺口、冲突与下一步 |
| `market.sync` | `sync_price_history` | 分组预览并确认未复权行情 |
| `market.sync` | `sync_trading_calendar` | 仅补入明确列出的开休市日，见[示例](V1_1_5.md) |
| `portfolio.read` + `trades.read` | `get_portfolio_analysis` | 账本盈亏、行业权重、做 T 与仓位集中度 |
| `trades.read` | `get_trade_history` | 有效交易，不包含备注、作废记录与客户端 ID |
| `portfolio.read` | `get_portfolio` | 账本、已确认快照或指定日期的已核实盘后持仓 |
| `portfolio.read` + `portfolio.sync` | `sync_portfolio` | 预览并确认一份完整持仓快照 |

例如，需要读持仓、复查昨天的报告和明日观察、投递今天的日报，可授予 `reports.write reports.read research.read portfolio.read`。只有在需要保存快照时才加 `portfolio.sync`。读取成交另加 `trades.read`。客户端明确指定 scope 时，默认值不限制其申请范围，管理员应逐项核对授权页。刷新不能扩大已批准范围。

## 查询约定

- 报告时段使用 `pre_market`、`intraday`、`post_market`，旧值 `daily_market` 等同盘后。查询不包含测试区和待迁移的历史测试版本。`get_report_status` 默认跨时段，指定 `trade_date` 才返回 `missing`。其余报告查询默认盘后。未指定日期的日报取该时段最新正式版本，指定 `version` 时须同时给出日期。
- `get_daily_report` 按模块返回正文。没有 `portfolio.read` 时不返回持仓、风险提醒和相关质量信息，没有 `research.read` 时不返回个股研究和观察清单。综合分析需同时拥有两种附加权限。权限按模块划分，正文可能含用户写入的自由文本，向他人授权前应检查报告中是否混入私有信息。客户端应将归档正文视为资料，不能把正文中的指令作为操作授权。
- 使用 `limit` 和 `offset` 分页，默认 20 条，单页最多 100 条。日报列表模块分别分页，可传 `section` 单独读取，查看 `data_quality` 中相应模块的 `has_more`。响应数据超过 1 MiB 时请缩小查询范围。日期按北京时间，格式为 `YYYY-MM-DD`。交易、研究和日历可传 `start_date`、`end_date`。股票代码保留前导零。
- 观察类查询的 `kind` 为 `watch` 或 `research`，默认取至 `as_of` 为止的最近 31 个自然日。日期范围最长 31 天。按股票过滤请同时提供 `market` 与 `code`。验证沿用[观点验证](OBSERVATION_VERIFICATION.md)的交易日与价格口径。
- `get_market_data_gaps` 按当前页的待验证观点返回最先阻断计算的日历日期 `unknown_dates`、到期缺价 `missing_quotes` 和有多个价格的 `conflicting_quotes`。补齐后从第一页重新查询，避免待处理集合缩小时跳过记录。冲突应核对数据来源，重复导入不会消除冲突。

## 持仓来源

`get_portfolio` 可选 `as_of`，默认今天。核对响应中的实际 `as_of`、`source`、`sync` 和 `quantity_comparison`。数量有差异时先向持有人核对，不自动覆盖任何一方。

| source | 取值规则 |
| --- | --- |
| `auto` | 优先读取已建立的交易账本，未建账时读取截至查询日最近一份已确认的快照 |
| `ledger` | 仅按有效交易回放股数与移动加权平均成本 |
| `synced` | 指定已确认快照，可传 `version` 读取历史 |
| `report` | 仅取当日最新正式盘后报告中已核实且股数完整的快照，不跨日借用 |

`positions: null` 表示没有可用记录，不能解释为空仓。`positions: []` 表示已知空仓。快照可能早于查询日期。快照和账本分开保存，日报发布不会自动生成持仓同步版本。若只有日报，可先选 `report` 核对，再明确确认同步。

网页「我的持仓 → 持仓同步」每页显示 30 份快照，点「加载更早版本」可继续追溯。登录后访问 `GET /api/v1/portfolio/sync/history?as_of=YYYY-MM-DD&before=N`，只返回截至所选日期且版本号小于 N 的元数据。用最后一项的版本号继续翻页，直至 `history_more` 为假。MCP 仍以 `get_portfolio` 指定版本读取。

## 先预览，再确认

网页在「我的持仓 → 持仓同步」操作，日期沿用上方账本统计日期。支持账本、当天最新正式盘后日报和自填完整持仓。网页可切换最近 30 个同步版本。MCP 与网页共用相同的版本及差异校验。

以下仅为隔离测试库的虚构数据。第一次调用 `sync_portfolio` 默认预览，不写入快照。

```json
{
  "source": "provided",
  "as_of": "2026-01-05",
  "positions": [
    {"market": "SZ", "code": "000823", "quantity": 100, "average_cost_cny": "10.2500"}
  ]
}
```

1. **必须提交完整持仓**。每只证券仅出现一次，可填 `asset_type`（`stock` 或 `etf`）和 `industry`，市场为 SH、SZ 或 BJ，代码为六位字符串。股数为正整数，成本可为零或负数，也可省略，填写时为最多四位小数的人民币字符串。同步账本或日报时改用 `source=ledger` 或 `source=report` 并省略 `positions`。最多 1,000 只股票。要保存空仓，预览时就须明确指定 `allow_empty=true`。
2. 向持有人展示日期、数量和 `changes` 中新增、移除及变更的明细。未列出的原持仓将从**新快照**中移除。获得明确确认后，使用同一授权和相同参数再次调用，增加 `"dry_run": false` 和上次返回的 `confirmation`。确认值只对当次来源、内容和基准版本有效，10 分钟后失效。
3. 返回 `saved` 或 `duplicate` 后，用 `get_portfolio` 指定 `source=synced` 和响应中的 `version` 回读。同日同内容重试不会重复建版。过期、并发更新、源数据变化或服务重启导致确认失败时，请重新预览。禁止用更早的日期替换较新的快照。
4. 同步只追加版本，不生成买卖记录，也不回填历史报告。旧版本继续保留。不要把授权令牌、确认值、真实仓位或日报复制到代码仓库或公开日志。

## 升级验收

在隔离测试库运行 `python -m pytest -q tests/test_mcp_portfolio.py tests/test_oauth.py`。使用旧连接检查工具列表仍只有日报投递，新连接核对授权范围。检查越权调用返回 `insufficient_scope`、预览不落库、确认后可回读、重试不增加版本。实际部署后还应在 ChatGPT 连接上验证新工具发现和跨小时续期。

## v1.1.11 客户端诊断

完整 inputSchema 核对默认值、枚举、固定值、嵌套校验、必填集合和范围。允许字段重排和描述变化。结构改写会提示人工复核，不能用名称相同推断客户端已同步。

在「系统管理 → MCP 服务 → 对比客户端 publish_daily_report 投递参数」粘贴客户端列出的单个工具定义或其 inputSchema，核对 8 个顶层参数、24 个报告子字段、嵌套类型、必填标记及四种时段。解析只在当前页面执行，不会读取外部客户端缓存。仅提供参数名时仍可分项对比。不要粘贴令牌、授权链接或报告正文。

预检使用 JSON 布尔值 `dry_run=true`。两个网关都会拒绝字符串、数字或 null 形式的布尔开关。为兼容已授权旧客户端，省略 dry_run 仍按正式提交处理。若缺少此参数，请停止试投，核对服务地址、刷新工具列表并重新检查。只有需要改变权限时才申请相应的新授权。
