# FinanceDesk V1.0 开发规范

## 1. 产品边界
个人自托管 A 股投研工作台。Dot 负责采集及分析，MCP 按授权投递、读取和同步快照，VPS 负责归档、展示及确定性统计。禁止看板主动获取付费行情、调用 AI 或自动交易。取消自选股票，保留明日观察。

## 2. 功能范围与交付顺序
- V1.0：市场总览、每日复盘、资讯雷达、个股研究、龙虎榜、公告中心、我的持仓、明日观察、历史报告、基础系统管理。
- V1.1：市场情绪、板块追踪、资金追踪、事件日历、风险中心、全局搜索。
- V1.2：交易日志、观点验证、持仓历史统计、周报月报。
- V1.3：策略回测、龙虎榜历史统计、深度研究。
所有股票链接统一进入个股档案。明日观察保存下一个交易日的观察对象、理由、触发条件、失效条件及后续表现。缺少后续价格时不计算结果。资讯页面显示最近入库时间，不宣称实时。
周报月报本地汇总，AI 总结由 Dot 提供。策略回测读取归档或手动导入的连续复权行情，考虑费用、停牌、涨跌停、未来函数。历史观点不能事后修改。

## 3. 技术架构
Vue 3 / TypeScript / Vite / Naive UI / ECharts；Python / FastAPI / Pydantic / SQLAlchemy 2 / Alembic；SQLite WAL；官方 Python MCP SDK（Streamable HTTP）；Docker Compose；Caddy（或已有反向代理）；GitHub Actions。
前后端分离开发、合一部署，MCP 独立运行。单仓库、模块化单体。多阶段镜像构建 Vue 静态资源，FastAPI 提供静态文件和同源 /api/v1 API，SPA 路由回退不得吞掉 API 404。
目录：frontend/、backend/、mcp_server/、schemas/、migrations/、scripts/、tests/、deploy/、.github/workflows/。
生产容器 app、mcp、可选 caddy；只有 app 挂载数据库，mcp 通过内部认证 API 写入。默认不暴露后端和数据库端口。开发端口建议 5173、8000、8001。

## 4. 数据模型
reports（交易日+类型唯一）、report_versions（不可变原始 JSON、版本号、哈希、生成时间、来源及核验状态）、trading_calendar、market_indices、market_sentiment、sector_daily、capital_flows、stocks、stock_daily、stock_research、news、announcements、market_events、dragon_tiger_records、dragon_tiger_seats、holdings、portfolio_snapshots、transactions、observations、observation_results、risk_alerts、backtest_results、data_sources、publish_logs、users、settings。
各明细关联报告版本，默认查询最新有效版本，避免跨版本混用。证券标识包含市场与代码，代码保留前导零。金额使用明确单位和精确十进制或整数最小货币单位。日期统一 Asia/Shanghai；时间戳保留偏移。交易日使用可维护交易日历。外键、唯一索引、事务与迁移必须启用。
当前持仓首版以外部已确认记录为准，日报保存独立历史快照；网页修改不得静默回写或反算历史。自动同步持仓的权限及数据归属须另行确认。

## 5. 日报数据契约
使用版本化 JSON Schema 与 Pydantic。顶层字段：schema_version、report_type、trade_date、timezone、generated_at、base_version、market_summary、market_indices、market_funds、sector_rankings、portfolio_snapshot、tomorrow_watchlist、announcements、dragon_tiger_list、risk_alerts、data_sources、data_quality、ai_analysis。其他市场情绪、行情、事件等按版本扩展。每个数据模块明确必填字段、单位、来源、观测日期、采集时间及状态。
状态：verified、partial、pending、unverified、failed、not_applicable。空值不是零；不使用旧数据填充当日缺失。来源冲突保留证据。核验状态属于数据提供方声明，服务端只做确定性验证，不假装独立核实行情。
龙虎榜记录以证券、交易日、上榜原因等标识区分，同一股票允许多个原因；席位买卖方向、排名和金额单独记录。
保留原始 JSON，支持迁移后重建索引，不重新调用行情接口。

## 6. MCP 与 API
旧凭据默认只允许 publish_daily_report。v0.4.0 的查询和快照同步需独立授权，详见 [MCP 权限](MCP_PORTFOLIO.md)。禁止删除报告、写交易账本及下单。
内部 POST /internal/v1/reports/publish：认证、限制请求大小、Schema 校验、交易日检查、幂等校验、版本校验、原子事务写入。
按交易日+报告类型识别报告；规范化业务内容后计算 SHA-256，排除请求 ID、生成时间等不影响业务内容的字段。重复报告返回原版本；补更必须声明 base_version，旧版或不完整数据不得覆盖已核验模块；冲突拒绝并保留原版本。明确字段级合并规则，不依赖 AI 判断覆盖。
返回 success、status（created/duplicate/updated/rejected/conflict/error）、trade_date、version、report_url；错误附稳定错误码和是否可重试。禁止返回持仓明细。超时及暂时性错误最多重试三次，同一份报告重复投递，不重新采集。
管理端 API：登录/退出、报告列表与详情/版本、市场模块、个股搜索与档案、持仓快照、观察与验证、日志、JSON 导入导出、备份恢复。均须认证；分页、日期筛选、参数化查询。导入复用投递校验。
MCP 与看板授权隔离：分别采用最小权限；按实际 ChatGPT 接入要求实现认证及续期，不在 URL、日志、前端或仓库放密钥。先做真实定时任务写入验证，再扩大实现。若无法无人值守投递，保留聊天日报和手动 JSON 导入兜底。

## 7. 前端
桌面侧栏、移动端响应式、浅色/深色主题、A 股默认红涨绿跌。首页一句结论、三个关键数字、两张关键图，按需展开。全局日期和股票搜索。资讯公告链接原文。明确来源、交易日、完整性、数据更新时间、空状态和错误状态。演示数据必须明显标注，不伪造实时行情。

## 8. 运行与安全
HTTPS；看板登录与 MCP 权限隔离；安全 Cookie、CSRF 防护、登录限流、密码强哈希；外部文本转义，禁止不可信 HTML；密钥由环境变量或秘密文件注入。禁止提交实际持仓、数据库和密钥到公开 GitHub。
SQLite 持久卷、WAL、busy timeout、单写入服务；备份使用 SQLite Online Backup，保留加密异机副本并定期恢复演练。
北京时间 20:30 投递，原有其他任务不变；建议 21:30 检查交易日日报缺失、03:00 备份，仅查询本地数据。通知可选 Server酱/Telegram。失败报告明确未入库。任务锁避免重复运行。
CI 执行前端类型检查/测试/构建、后端测试、迁移与容器启动测试。镜像版本固定，升级前备份数据库并提供回滚/恢复说明。单人轻量部署起点 1 核 2GB，实际按负载调整。

## 9. 开发验收
先实现最小 MCP 投递与模拟报告，验证真实 Dot 任务可写入、无需在线确认及认证续期；若无法验证，不更改现有定时交付方式。
- 同内容重复投递只产生一个版本；并发重复也不产生重复数据。
- 补更保留旧版，旧 base_version 冲突；未核实数据不得覆盖已核实内容。
- 失败可重试或手动导入，无新增财经数据调用。
- 网页读取需登录。MCP 按工具和字段检查授权，不记录密钥。
- 日期切换、个股代码搜索、移动端、空数据展示正常。
- 交易日边界、周末节假日、时区、公告日期正确。
- 数据库事务失败回滚、重启持久化、备份可恢复、升级迁移可验证。
- 回测无前视偏差，缺数据不产生虚假收益。
- 不实现自选股、实时盯盘、自动下单、多用户体系或独立 AI/行情采集服务。

## 10. 当前状态
本文件是开发基线，不代表程序已经实现或测试通过。具体 JSON 字段类型、OAuth 接入细节、持仓同步方式以及镜像依赖版本需在开发阶段固化。技术选型为当前设计建议，后续变更应记录理由。
