# FinanceDesk 基础版本启动与验收

当前为 0.1.0 开发版，主要功能已有基础实现，仍需发布及实际部署验收。预构建镜像发布后可按 [镜像安装与升级](RELEASE.md) 部署。无行情接口、无 AI API、无真实持仓或行情数据。

## 1. 部署预构建镜像

下载 docker-compose.yml 即可，不需要克隆源码或生成密码哈希。默认项目 financedesk、服务 app、命名卷 archive/backups。可选 .env 仅用于 FINANCEDESK_IMAGE、WEB_ORIGIN、WEB_PORT 部署参数。

```sh
docker compose pull
docker compose up -d --wait
docker compose ps
docker compose exec app python -m backend.cli setup-code
```

首次打开页面输入服务器授权码、管理员账号、至少十字符密码。初始化成功后授权码永久失效。后台修改管理员账号或密码会注销所有会话。

默认监听 VPS 127.0.0.1:8080。使用 SSH 隧道 `ssh -L 8080:127.0.0.1:8080 user@vps` 后在本机打开 http://localhost:8080；若使用公网 HTTPS 反向代理，设置 WEB_ORIGIN 为准确的 HTTPS 地址并代理到宿主机 127.0.0.1:8080。禁止代理 /internal/ 路径。监听地址和访问源属于部署安全边界，不通过浏览器动态修改。

源码开发时先执行 `docker build -t financedesk:local .`，再使用 `FINANCEDESK_IMAGE=financedesk:local docker compose up -d --wait`。

## 2. 试用

登录系统管理，先导入 examples/calendar.demo.json，再导入 examples/report.demo.json。示例只用于独立测试环境，不要导入生产库。生产需维护已核实的交易日历。相同日报应返回 duplicate，不增加版本；未登录访问 /api/v1/reports 应返回 401。

## 3. MCP

系统管理 → MCP 服务管理：启用 MCP，填写公网 HTTPS /mcp 地址或本地测试地址；创建命名 Token、选择有效期，验证管理员密码后复制仅显示一次的 Token。服务与 Web 共用 8000 容器端口，独立鉴权。仅开放 publish_daily_report(report)，不开放数据读取或交易。

已有反向代理可为 MCP 设置独立域名，将精确 /mcp 路径转发至 127.0.0.1:8080/mcp，保留 Host 头并验证 TLS。网页配置的外部 URL 及 WEB_ORIGIN 决定 Host 允许列表。不要把 /internal/ 代理给公网。Token 测试只核验本地鉴权；实际 MCP Inspector、ChatGPT/Dot 外部协议与定时投递仍需验证。静态 Bearer 不是 OAuth，也不代表已经通过 ChatGPT 无人值守授权。详细旧部署迁移见 SETTINGS.md。

## 4. 日报协议

所有 section 必须出现，并在 data_quality 中逐一声明状态。空值不是 0。股票使用 market=SH/SZ/BJ + 六位字符串 code，不能丢前导零。明日观察 type=stock/sector/event。已核实的市场行情、持仓与板块记录须关联当日已核实数据源。来源包含 id、provider、tool、data_date、acquired_at、status。来源核验属于提供方声明，VPS 不独立查询行情。

建议字段（记录级完整类型将继续固化）：name、code、market、pct_change（百分数，例如 1.2 表示 1.2%）、close、amount_cny、quantity、cost_cny、market_value_cny、daily_pnl_cny、unrealized_pnl_cny、reason、trigger、invalidation、url、seats。金额明确单位，当前保存原始 JSON，不做未经验证的计算。
补更提交完整报告，base_version 必须是最新版本，generated_at 必须更新，不能把已核实模块降为未核实。后端目前按模块而非字段保护版本，不自动合并部分报告。相同业务内容重复提交不产生新版本；生成时间和来源取得时间不影响内容哈希。

## 5. 备份和维护

```sh
docker compose exec app python -m backend.cli backup --output /backups/manual-20260105.sqlite3
docker compose cp app:/backups/manual-20260105.sqlite3 ./manual-20260105.sqlite3
```

备份含私有持仓及会话哈希，须加密后异机保存。恢复时先停止 app/mcp，备份现有卷并清理旧 WAL/SHM，离线恢复到 archive 卷后重启，使用 SQLite integrity_check 验证并清除旧 sessions。现已支持 [WebDAV 加密自动备份、执行记录及恢复文件校验](WEBDAV_BACKUP.md)。生产库实际替换仍须离线操作，缺报告警及外部通知见系统健康章节。

## 6. 交易日志与持仓统计

支持独立本地交易账本、期初持仓、买卖及作废、移动加权成本、日报快照核对与历史市值曲线。详见 [交易日志及统计口径](TRADE_LEDGER.md)。不会改写 Dot 历史报告。

## 7. 明日观察与历史观点验证

基于首版日报原始观点及已归档收盘价统计后续 1、3、5、10、20 个交易日的价格变化，区分事前与回顾性记录。条件性观点不自动评分。详见 [验证口径](OBSERVATION_VERIFICATION.md)。

## 8. 周报与月报

按北京时间自然周或自然月自动汇总本地日报，标注覆盖率，支持指数、板块、资金、持仓、龙虎榜、资讯及观点验证统计和 JSON 导出。详见 [周月报口径](PERIOD_REPORTS.md)。不新增 AI 或行情调用。

## 9. 策略回测

支持手动导入 CSV/JSON 连续行情、单股票双均线策略、下一交易日开盘成交假设、费用滑点、停牌和涨跌停保护、收益/回撤及历史回测保存。详见 [回测数据与规则](BACKTEST.md)。首版不处理公司行为和真实盘口，不自动查询行情。

## 10. 系统健康与异常通知

网页可启用本地监控，可选 Server酱（Turbo/³）、Telegram 通知。支持日报缺失、交易日历、MCP 最近投递、WebDAV 备份及磁盘预警；告警去重、队列重试、每日上限和手动通道测试。详见 [监控配置与边界](MONITORING.md)。

## 11. 开发与测试

后端：Python 3.12、pip install -r backend/requirements.txt -r backend/requirements-dev.txt、python -m pytest -q（包含 MCP 初始化、工具列表和转发测试）；环境变量 FINANCEDESK_DB 指向独立测试目录；alembic upgrade head 后 uvicorn backend.main:create_app --factory --port 8000。
前端：cd frontend && npm ci && npm run dev；本地开发设置 WEB_ORIGIN=http://localhost:5173。npm run build 执行类型检查及生产构建。

已实现：基础日报契约、不可变版本归档、并发幂等、交易日历导入、会话登录、单向 MCP、股票历史索引、日报模块页面、查询筛选、导入导出、手动一致性备份、Docker 配置及 CI。
未完成：正式 OAuth/续期、字段级精确数据模型和合并、完整条件触发验证、Dot AI 周月报独立总结、多策略/组合回测与公司行为模型、生产库自动恢复与外部独立可用性监测（本地监控、WebDAV 自动备份及可选通知已实现）。当前模块采用 JSON 投影与股票索引，不是开发规范中全部独立业务表。所有功能上线前须通过 CI 及实际部署验证。
