# FinanceDesk

个人 AI 投研工作台，面向 A 股每日复盘、研究记录、持仓管理与历史验证。采用私有化部署，网页不主动采集行情。

> 当前源码版本为 1.1.19。镜像发布由 main 更新、版本标签或 Actions 手动触发，实际 Dot 定时投递仍需验证。默认单容器 Compose 使用宿主机相对目录 `./data`、`./backups` 持久化数据，Web 界面与 `/mcp` 共用同一端口与域名；管理员、MCP、备份、通知及监控均在网页配置中心动态管理。

## 架构

Dot 负责采集、核实和分析。MCP 依授权开放 20 个工具，含 15 个查询工具以及日报投递、持仓同步、行情和交易日历补全。VPS 负责归档、展示、检索和确定性统计。SQLite WAL 保留日报及版本、加密配置中心、独立交易账本、版本化持仓快照和回测记录。Vue 3 / TypeScript / Naive UI / ECharts + FastAPI / SQLAlchemy / Alembic，单容器单端口合一部署（`/mcp` 支持独立 Bearer Token 和 OAuth 访问令牌，不读取 Web Cookie），Docker Compose。

## 已实现的基础功能

| 分组 | 功能 |
| --- | --- |
| 市场研究 | 指数概览、板块热力图、每日复盘、市场情绪、板块追踪、资金追踪、龙虎榜 |
| 资讯与事件 | 资讯雷达、公告中心、事件日历 |
| 投资管理 | 股票与 ETF 持仓、成本及行业权重、做 T 复盘、交易日志、个股研究与日 K、明日观察、风险中心 |
| 历史研究 | 自动发布中心、已备稿定时发布、历史报告批量复检、数据治理、周报月报、条件观点验证、分方向与周期统计、三种策略与组合回测 |
| 系统管理 | 基础设置（首次安装向导/账号密码/时区）、MCP 服务与动态令牌、WebDAV 加密备份与恢复校验、Server酱 分时段报告推送、Server酱/Telegram 异常告警、系统健康监控、数据来源、股票搜索、交易日历、投递记录、日报导入导出 |

不开发自选股票、实时盯盘、自动下单或独立行情采集。历史数据不因本地账本修改而改变；统计缺失明确标注，不以零值或旧行情替代。

## 部署与文档

- [Docker 镜像发布状态](https://github.com/lwhx/FinanceDesk/actions/workflows/release.yml)：main 最新通过发布检查的镜像为 `ghcr.io/lwhx/financedesk:latest`（须首次发布成功后方可拉取），正式版本使用 `vX.Y.Z` 标签。

- [v1.1.19 严格修订、任务迁移与行情追溯](docs/V1_1_19.md)
- [v1.1.18 入库验收、来源核对与发布处理清单](docs/V1_1_18.md)
- [v1.1.17 协议核对、行情证据与发布治理](docs/V1_1_17.md)
- [v1.1.16 交付核对、证据修订与备份历史](docs/V1_1_16.md)
- [v1.1.15 业务验收、发布质量和本地恢复演练](docs/V1_1_15.md)
- [v1.1.14 授权、数据修订与端到端验收](docs/V1_1_14.md)
- [v1.1.13 客户端授权诊断、证据修订与验收](docs/V1_1_13.md)
- [v1.1.12 令牌管理、ChatGPT 授权与升级验收](docs/V1_1_12.md)
- [v1.1.11 分时段交付、严格预检、行情补全与备份核对](docs/V1_1_11.md)
- [v1.1.10 投递参数保护、行情核验、备份重试与客户端诊断](docs/V1_1_10.md)
- [v1.1.9 行情证据、发布诊断、备份调度与三项健康状态](docs/V1_1_9.md)
- [v1.1.8 行情时间核验、任务与归档对照、备份及历史修订](docs/V1_1_8.md)
- [v1.1.7 行情逐行核验、发布向导、历史修订及升级验收](docs/V1_1_7.md)
- [Dot 三时段模板与可预检的完整 JSON](docs/DOT_PUBLICATION.md)
- [v1.1.6 收盘与成交量核对、发布目标、行情任务和升级验收](docs/V1_1_6.md)
- [v1.1.5 行情核验、批量同步、推送诊断与升级](docs/V1_1_5.md)
- [v1.1.4 投递预检、行情补全与上线验收](docs/V1_1_4.md)
- [v1.1.3 历史字段兼容、统计修复与发布提醒](docs/V1_1_3.md)
- [v1.1.2 复盘阅读、中文字段与金融数值](docs/V1_1_2.md)
- [v1.1.1 部署诊断、发布计划、批量复检与数据治理](docs/V1_1_1.md)
- [v1.1.0 自动发布中心、缺报补录与预约](docs/V1_1_0.md)
- [v1.0.3 报告复检、字段兼容及部署诊断](docs/V1_0_3.md)
- [v1.0.2 Server酱 报告推送、故障排查与升级](docs/V1_0_2.md)
- [v1.0.1 维护更新、验证与升级步骤](docs/V1_0_1.md)
- [v1.0.0 升级指南、版本变化和 MCP 行情同步示例](docs/V1.md)
- [MCP 双向读写、持仓同步和权限迁移](docs/MCP_PORTFOLIO.md)
- [v0.3.0 三时段日报、投递样稿与升级说明](docs/MARKET_SESSIONS.md)
- [v0.2.1 日报预检、测试归档和升级迁移](docs/RELIABLE_REPORTS.md)
- [ChatGPT Pro OAuth 配置与自动续期](docs/CHATGPT_OAUTH.md)
- [源码部署与快速开始](docs/QUICKSTART.md)
- [镜像发布、安装与升级](docs/RELEASE.md)
- [配置中心与首次安装](docs/SETTINGS.md)
- [WebDAV 备份与恢复](docs/WEBDAV_BACKUP.md)
- [交易日志](docs/TRADE_LEDGER.md)
- [观点验证](docs/OBSERVATION_VERIFICATION.md)
- [周月报](docs/PERIOD_REPORTS.md)
- [策略回测](docs/BACKTEST.md)
- [监控与通知](docs/MONITORING.md)
- [开发规范（规划范围，不代表全部已实现）](docs/DEVELOPMENT.md)

升级保留已有授权。要新增行情补全、读取持仓或同步快照权限，请在「系统管理 → MCP 服务」中选择新连接权限并重新授权。

系统支持盘前简报、开盘分析和盘后复盘独立归档、告警及观点验证。旧的 `daily_market` 与 `post_market` 共享盘后版本。原有 Bearer Token 继续有效。实际 ChatGPT 续期和 Dot 无人值守投递需在部署环境验收。部署前先使用独立测试环境确认真实 WebDAV、通知渠道与 Dot 连接。不得向仓库提交真实持仓、报告、数据库及部署密钥。
