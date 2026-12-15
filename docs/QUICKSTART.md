# FinanceDesk 基础版本启动与验收

当前为 0.1.0 开发版，主要功能已有基础实现，仍需发布及实际部署验收。预构建镜像发布后可按 [镜像安装与升级](RELEASE.md) 部署。无行情接口、无 AI API、无真实持仓或行情数据。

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
docker compose pull app mcp
docker compose up -d --no-build --wait
docker compose exec app python -m backend.cli setup-code
```

首次打开浏览器访问 `http://localhost:18765` 将自动进入 **FinanceDesk 初始化设置** 向导，输入上方 CLI 输出的一次性初始化授权码并创建管理员账号、密码、时区与访问地址；完成后安装入口自动永久关闭且授权码立即失效。后续所有业务设置（管理员改密、MCP 开关与动态 Token、WebDAV 加密备份、消息通知、监控阈值）均在「系统管理」与「系统健康」页面动态生效，无需修改 Compose 或重启容器。详见 [配置中心与首次安装指南](SETTINGS.md)。

默认 Web 仅监听 `127.0.0.1:18765`，MCP 仅监听 `127.0.0.1:18766`（可通过 `.env` 中的 `WEB_PORT` / `MCP_PORT` 调整）。`mcp` 容器仅以只读方式挂载 `./mcp_bridge:/run/bridge:ro`，不挂载数据库目录也不接触 `FINANCEDESK_MASTER_KEY`。

- **宿主机相对路径持久化**：默认将数据存放在 `docker-compose.yml` 同级目录的 `./data`（SQLite 数据库）、`./backups`（本地备份与暂存恢复文件）与 `./mcp_bridge`（容器间桥接密钥），无需额外环境变量，方便直接打包迁移整机目录。容器以非 root 用户 `10001:10001` 运行，`scripts/init_dirs.sh` 会自动创建目录并设为 `10001:10001` 与最小权限 `0700`（切勿使用 `chmod 777`）。
- **旧版 Docker 命名卷迁移**：若此前使用旧版命名卷（`financedesk_archive`、`financedesk_backups`、`financedesk_mcp_bridge`），升级 Compose 前请先停止服务，再执行迁移脚本（自动先做 SQLite 一致性备份、无损复制并保留旧卷，拒绝覆盖已有目标数据）：
  ```sh
  docker compose stop app mcp
  bash scripts/migrate_volumes.sh --project financedesk
  docker compose up -d --no-build --wait
  ```
- **反向代理与 HTTP 提示**：Nginx/Caddy 反代 Web 时建议透传 `Host`（如 Nginx `proxy_set_header Host $host;`），或在 `.env` 中启用 `TRUST_PROXY_HEADERS=1` 以采信 `X-Forwarded-Host` / `X-Forwarded-Proto`；**禁止代理 `/internal/` 路径给公网**。系统允许在局域网或内网隧道下使用纯 HTTP 访问（网页会给出明文传输提示且 Cookie 不设 `Secure`），公网访问请务必使用 HTTPS。

从旧版升级时，在 `.env` 中补充 `FINANCEDESK_MASTER_KEY` 后直接启动，系统将在首次迁移至 `0006` 时自动把旧环境变量中的管理员哈希、WebDAV、通知、监控与旧 MCP Bearer 令牌一次性导入 SQLite 加密配置中心，升级完成后即可清理旧环境变量。

## 2. 试用

登录系统管理，先导入 examples/calendar.demo.json，再导入 examples/report.demo.json。这两个文件只用于测试，不是真实市场数据，不应在生产库导入。生产交易日历需要用户维护已核实的开闭市日期。缺失日历拒绝投递，不把工作日默认为交易日。
重复导入相同样稿应返回 duplicate，版本仍为 1。通过历史报告和日期筛选检查归档，尝试未登录访问 /api/v1/reports，应返回 401。

## 3. MCP

服务入口 `/mcp`，仅开放 `publish_daily_report(report)`。请在网页「系统管理 → MCP 服务」中创建并管理 Bearer Token（吊销与启停均即时生效）；动态令牌鉴权尚**不是 ChatGPT OAuth、令牌续期或 Dot 定时任务无人值守兼容性的证明**。
可用 MCP Inspector 或兼容客户端测试，HTTP 请求携带 `Authorization: Bearer <网页生成的 fdm_... 令牌>`。独立 `mcp` 容器仅通过桥接密钥与 `app` 通信，无数据库读取权限。

如需通过公网 HTTPS 访问 MCP，请使用自有反向代理（如 Nginx、Caddy、宝塔等）单独代理 `/mcp` 至 `127.0.0.1:18766`：
- 仅代理 `/mcp` 与 `/mcp/*` 路径，限制请求体最大 `4MB`，不暴露 Web 管理后台与 `/internal/`。
- `MCP_ALLOWED_HOSTS` 默认留空不限制 Host，由高熵 Bearer Token 鉴权；如需按域名收紧可按需配置。
- 公开前审核授权与限流；当前仅动态 Bearer 令牌验证，不建议当作已通过生产 ChatGPT OAuth 接入。
- 首先验证 Dot 在实际 20:30 定时任务的授权、审批、续期及重试，确认成功前保持原有日报交付。

## 4. 日报协议

所有 section 必须出现，并在 data_quality 中逐一声明状态。空值不是 0。股票使用 market=SH/SZ/BJ + 六位字符串 code，不能丢前导零。明日观察 type=stock/sector/event。已核实的市场行情、持仓与板块记录须关联当日已核实数据源。来源包含 id、provider、tool、data_date、acquired_at、status。来源核验属于提供方声明，VPS 不独立查询行情。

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

支持手动导入 CSV/JSON 连续行情、单股票双均线策略、下一交易日开盘成交假设、费用滑点、停牌和涨跌停保护、收益/回撤及历史回测保存。详见 [回测数据与规则](BACKTEST.md)。首版不处理公司行为和真实盘口，不自动查询行情。

## 10. 系统健康与异常通知

Compose 默认启用本地监控，可选 Server酱（Turbo/³）、Telegram 通知。支持日报缺失、交易日历、MCP 最近投递、WebDAV 备份及磁盘预警；告警去重、队列重试、每日上限和手动通道测试。详见 [监控配置与边界](MONITORING.md)。

## 11. 开发与测试

后端：Python 3.12、pip install -r backend/requirements.txt -r backend/requirements-dev.txt、python -m pytest -q（包含 MCP 初始化、工具列表和转发测试）；环境变量 FINANCEDESK_DB 指向独立测试目录；alembic upgrade head 后 uvicorn backend.main:create_app --factory --port 8000。
前端：cd frontend && npm ci && npm run dev；本地开发设置 WEB_ORIGIN=http://localhost:5173。npm run build 执行类型检查及生产构建。

已实现：基础日报契约、不可变版本归档、并发幂等、交易日历导入、会话登录、单向 MCP、股票历史索引、日报模块页面、查询筛选、导入导出、手动一致性备份、Docker 配置及 CI。
未完成：正式 OAuth/续期、字段级精确数据模型和合并、完整条件触发验证、Dot AI 周月报独立总结、多策略/组合回测与公司行为模型、生产库自动恢复与外部独立可用性监测（本地监控、WebDAV 自动备份及可选通知已实现）。当前模块采用 JSON 投影与股票索引，不是开发规范中全部独立业务表。所有功能上线前须通过 CI 及实际部署验证。
