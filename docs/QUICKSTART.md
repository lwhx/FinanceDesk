# FinanceDesk 基础版本启动与验收

当前源码版本为 1.1.4。预构建镜像发布后可按 [镜像安装与升级](RELEASE.md) 部署。数据来自已授权的 MCP 客户端或手动导入，项目不附带真实持仓和行情。

从 v1.1.2 或 v1.1.3 升级请参阅 [v1.1.4 验收清单](V1_1_4.md)。

## 1. 本地或 VPS 启动

正式部署直接拉取预构建镜像，无需下载源码或本地构建（本地源码开发可使用 `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build`）：

```sh
cp .env.example .env
docker run --rm ghcr.io/lwhx/financedesk:latest python -m backend.cli keygen
```
将生成的 32 字节 Base64URL 密钥填入 `.env` 中的 `FINANCEDESK_MASTER_KEY`（纯内存用于加密数据库中的敏感业务凭据，不落盘 `/data`）。

```sh
chmod 600 .env
bash scripts/init_dirs.sh
docker compose pull
docker compose up -d --no-build --wait
docker compose exec app python -m backend.cli setup-code
```

首次打开浏览器访问 `http://localhost:18765` 将自动进入 **FinanceDesk 初始化设置** 向导，输入上方 CLI 输出的一次性初始化授权码并创建管理员账号、密码、时区与访问地址；完成后安装入口自动永久关闭且授权码立即失效。后续所有业务设置（管理员改密、MCP 开关与动态 Token、WebDAV 加密备份、消息通知、监控阈值）均在「系统管理」与「系统健康」页面动态生效，无需修改 Compose 或重启容器。详见 [配置中心与首次安装指南](SETTINGS.md)。

默认单容器监听 `127.0.0.1:18765`（可通过 `.env` 中的 `WEB_PORT` 调整），Web 管理界面与 `/mcp` 端点共用同一端口与同一域名。`/mcp` 路由支持独立 Bearer Token 和 OAuth 访问令牌，不读取浏览器会话 Cookie，默认只开放 `publish_daily_report`。

- **宿主机相对路径持久化**：默认将数据存放在 `docker-compose.yml` 同级目录的 `./data`（SQLite 数据库）与 `./backups`（本地备份与暂存恢复文件），无需额外环境变量，方便直接打包迁移整机目录。容器启动入口会自动将 `./data` 与 `./backups` 修正为 `10001:10001`（`0700`）并立即降权为非 root `10001:10001` 运行业务进程（切勿使用 `chmod 777`）；`scripts/init_dirs.sh` 可用于预先创建目录或检查是否遗留旧版命名卷。
- **旧版 Docker 命名卷迁移**：若此前使用旧版命名卷（`financedesk_archive`、`financedesk_backups`），升级 Compose 前请先停止服务，再执行迁移脚本（自动先做 SQLite 一致性备份、无损复制并保留旧卷，拒绝覆盖已有目标数据）：
  ```sh
  docker compose stop
  bash scripts/migrate_volumes.sh --project financedesk
  docker compose up -d --no-build --wait
  ```
- **反向代理与 HTTP 提示**：Nginx/Caddy/宝塔只需配置**一个域名**反代至 `127.0.0.1:18765` 即可同时提供 Web 与 `/mcp`（建议透传 `Host`，如 Nginx `proxy_set_header Host $host;`，或在 `.env` 中启用 `TRUST_PROXY_HEADERS=1`；**禁止代理 `/internal/` 路径给公网**）。系统允许在局域网或内网隧道下使用纯 HTTP 访问（网页会给出明文传输提示且 Cookie 不设 `Secure`），公网访问请务必使用 HTTPS。

从旧版升级时，在 `.env` 中补充 `FINANCEDESK_MASTER_KEY` 后直接启动，系统将在首次迁移至 `0006` 时自动把旧环境变量中的管理员哈希、WebDAV、通知、监控与旧 MCP Bearer 令牌一次性导入 SQLite 加密配置中心，升级完成后即可清理旧环境变量。

## 2. 试用

登录系统管理，先导入 examples/calendar.demo.json，再导入 examples/report.demo.json。这两个文件只用于测试，不是真实市场数据，不应在生产库导入。生产交易日历可由获授权的客户端[自动补全](V1.md)，也可手动维护。缺失日历拒绝投递，不把工作日默认为交易日。
日报样稿已标记为测试。预检后点击「确认导入测试区」，在「测试归档」核对 V1，正式历史列表应保持不变。重复导入相同样稿应返回 duplicate，版本仍为 1。尝试未登录访问 /api/v1/reports，应返回 401。

从 v0.4.0 升级请保留原数据库、主密钥和全部授权，见 [v1.0.0 发布说明](V1.md)。

从 v0.3.0 升级无需更换密钥，旧令牌仍只允许投递。需要读取或保存持仓时，见 [MCP 权限与同步](MCP_PORTFOLIO.md)。

从 v0.2.1 升级可直接沿用原配置。新时段的投递样稿、历史筛选和独立告警见[三时段日报](MARKET_SESSIONS.md)。

从 v0.2.0 升级时，请核对[历史测试版本迁移预览和质量回执](RELIABLE_REPORTS.md)。

## 3. MCP

服务入口 `/mcp`（与 Web 同域名同端口，例如 `https://desk.example.com/mcp`），默认开放 `publish_daily_report(report, dry_run=False)`。请在网页「系统管理 → MCP 服务」中创建并管理 Bearer Token（吊销、过期与启停均即时生效）。也可单独启用 [ChatGPT Pro OAuth 与令牌续期](CHATGPT_OAUTH.md)。
可用 MCP Inspector 或兼容客户端测试，HTTP 请求携带 `Authorization: Bearer <网页生成的 fdm_... 令牌>`。

公网 HTTPS 反向代理注意事项：
- 仅需一个域名反代至 `127.0.0.1:18765`，建议限制请求体最大 `4MB` 并屏蔽 `/internal/` 路径。
- 公开前审核授权与限流；完成实际 ChatGPT 连接与跨小时续期验证。
- 首先验证 Dot 在实际 20:30 定时任务的授权、审批、续期及重试，确认成功前保持原有日报交付。

## 4. 日报协议

`report_type` 可选 `pre_market`、`intraday`、`post_market`，省略或使用 `daily_market` 归入盘后。所有 section 必须出现，并在 data_quality 中逐一声明状态。空值不是 0。股票使用 market=SH/SZ/BJ + 六位字符串 code，不能丢前导零。明日观察 type=stock/sector/event。已核实的市场行情、持仓与板块记录须关联当日已核实数据源。来源包含 id、provider、tool、data_date、acquired_at、status。来源核验属于提供方声明，VPS 不独立查询行情。

建议字段（记录级完整类型将继续固化）：name、code、market、pct_change（百分数，例如 1.2 表示 1.2%）、close、amount_cny、quantity、cost_cny、market_value_cny、daily_pnl_cny、unrealized_pnl_cny、reason、trigger、invalidation、url、seats。金额明确单位，当前保存原始 JSON，不做未经验证的计算。
补更提交完整报告，base_version 必须是最新版本，generated_at 必须更新，不能把已核实模块降为未核实。后端目前按模块而非字段保护版本，不自动合并部分报告。相同业务内容重复提交不产生新版本；生成时间和来源取得时间不影响内容哈希。

## 5. 备份和维护

```sh
docker compose exec app python -m backend.cli backup --output /backups/manual-20260105.sqlite3
docker compose cp app:/backups/manual-20260105.sqlite3 ./manual-20260105.sqlite3
```

备份含私有持仓及会话哈希，须加密后异机保存。恢复时先停止 app/mcp，备份现有 `./data` 并清理旧 WAL/SHM，将已校验的恢复文件复制到 `./data/financedesk.sqlite3`（保持属主 `10001:10001`、权限 `600`）后重启，使用 SQLite integrity_check 验证并清除旧 sessions。现已支持 [WebDAV 加密自动备份、执行记录及恢复文件校验](WEBDAV_BACKUP.md)。生产库实际替换仍须离线操作，缺报告警及外部通知见系统健康章节。

## 6. 交易日志与持仓统计

支持独立本地交易账本、期初持仓、买卖及作废、移动加权成本、日报快照核对与历史市值曲线。详见 [交易日志及统计口径](TRADE_LEDGER.md)。不会改写 Dot 历史报告。

## 7. 明日观察与历史观点验证

基于首版日报原始观点及已归档收盘价统计后续 1、3、5、10、20 个交易日的价格变化，区分事前与回顾性记录。条件性观点不自动评分。详见 [验证口径](OBSERVATION_VERIFICATION.md)。

## 8. 周报与月报

按北京时间自然周或自然月自动汇总本地日报，标注覆盖率，支持指数、板块、资金、持仓、龙虎榜、资讯及观点验证统计和 JSON 导出。详见 [周月报口径](PERIOD_REPORTS.md)。不新增 AI 或行情调用。

## 9. 策略回测

支持手动导入 CSV/JSON 连续行情、双均线、通道突破、买入持有和组合回测、下一交易日开盘成交假设、费用滑点、停牌和涨跌停保护、收益/回撤及历史回测保存。详见 [回测数据与规则](BACKTEST.md)。回测不处理公司行为和真实盘口，不自动查询行情。

## 10. 系统健康与异常通知

Compose 默认启用本地监控，可选 Server酱（Turbo / ³ / Max）、Telegram 通知。通过「系统管理 → 消息通知」可为 Server酱 [单独订阅三个时段的正式报告](V1_0_2.md)，默认关闭。支持日报缺失、交易日历、MCP 最近正式投递、OAuth 刷新失败与到期提醒、WebDAV 备份及磁盘预警；告警去重、队列重试、每日上限和手动通道测试。详见 [监控配置与边界](MONITORING.md)。

## 11. 开发与测试

后端：Python 3.12、pip install -r backend/requirements.txt -r backend/requirements-dev.txt、python -m pytest -q（包含 MCP 初始化、工具列表和转发测试）；环境变量 FINANCEDESK_DB 指向独立测试目录；alembic upgrade head 后 uvicorn backend.main:create_app --factory --port 8000。
前端使用 Node.js 22.6 及以上版本，运行 `cd frontend && npm ci && npm run dev`。本地开发设置 `WEB_ORIGIN=http://localhost:5173`。`npm run build` 依次运行图表测试、类型检查和生产构建。

已实现：基础日报契约、不可变版本归档、并发幂等、交易日历导入、会话登录、按权限读写的 MCP、股票历史索引、日报模块页面、查询筛选、导入导出、手动一致性备份、Docker 配置及 CI。
未完成：生产环境 ChatGPT 续期与定时投递验收、字段级精确数据模型和合并、盘中条件触发验证、Dot AI 周月报独立总结、回测公司行为模型、生产库自动恢复与外部独立可用性监测（本地监控、WebDAV 自动备份及可选通知已实现）。当前模块采用 JSON 投影与股票索引，不是开发规范中全部独立业务表。所有功能上线前须通过 CI 及实际部署验证。
