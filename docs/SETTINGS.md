# 配置中心、首次安装与旧版本升级指南

FinanceDesk 将部署参数与日常业务配置彻底分离：Docker Compose 仅保留镜像、端口、数据卷、唯一主加密密钥与可选反代/网络边界参数；管理员账号密码、MCP 服务与动态令牌、WebDAV 备份、消息通知与系统监控均在网页后台动态管理并即时生效。

## 1. 主加密密钥（`FINANCEDESK_MASTER_KEY`）

- 所有写入 SQLite `app_settings` 表的敏感凭据（WebDAV 密码与加密密钥、Server酱 SendKey、Telegram Bot Token 与 Chat ID）均通过 `FINANCEDESK_MASTER_KEY` 经 HKDF-SHA256 派生的子密钥执行 **AES-256-GCM + 配置键 AAD** 认证加密。
- 主密钥仅存在于容器环境变量与进程内存中，**绝不落盘 `/data`**。
- 生成命令：
  ```sh
  docker run --rm ghcr.io/lwhx/financedesk:latest python -m backend.cli keygen
  ```
- **备份提醒**：请将 `FINANCEDESK_MASTER_KEY` 与 WebDAV 备份加密密钥分别离线抄录保管。丢失 `FINANCEDESK_MASTER_KEY` 时无法解密已保存的第三方密码与通知凭据，系统会拒绝启动而不静默重置。

## 2. 首次安全安装向导（防抢注）

首次启动容器后，访问 Web 地址将自动进入 **FinanceDesk 初始化设置** 向导：

1. 在宿主机获取一次性初始化授权码（防止公网部署时被他人抢先注册管理员）：
   ```sh
   docker compose exec app python -m backend.cli setup-code
   ```
   （也可在首次部署 `.env` 中预设 `FINANCEDESK_SETUP_TOKEN` 覆盖默认授权码。）
2. 在网页填写管理员账号、密码（至少 10 位）、系统名称、系统时区、访问地址（Origin）以及初始化授权码，提交完成初始化。
3. 初始化完成后：
   - `/api/v1/setup` 入口**永久关闭**（返回 `404`）；
   - 安装 nonce 自动删除，一次性授权码立即失效。

## 3. 网页配置中心模块

登录后进入 **系统管理** 与 **系统健康**：

| 模块 | 动态生效能力 |
| --- | --- |
| **基础设置** | 系统名称、展示/调度时区（A 股交易日历与 09:15 验证基准固定北京时间）、访问地址（Origin）、管理员账号与密码修改（修改后自动吊销全量会话） |
| **MCP 服务** | [ChatGPT Pro OAuth](CHATGPT_OAUTH.md)、[新连接权限和持仓同步](MCP_PORTFOLIO.md)、启停 MCP 鉴权（停用立即 `503`）、对外访问地址、创建带有效期的动态 Bearer Token（需管理员密码二次确认，活跃上限 50 个）、即时吊销（`401`）、容器连通测试与投递溯源日志 |
| **备份与恢复** | WebDAV HTTPS 地址、账号密码（跨主机改址禁止复用旧密码）、一键生成 32B 备份密钥、定时时间、保留份数、连接测试、立即备份、远端列表浏览、下载解密至暂存区完整性校验与一键清理暂存副本 |
| **消息通知** | [Server酱 报告订阅](V1_0_2.md)、Server酱 / Telegram 告警、每日上限、独立测试、自动刷新。撤销报告订阅会取消对应的待发任务，更换密钥会使该通道的旧队列过期 |
| **系统监控** | 监控开关、日报截止时间、磁盘已用/剩余阈值、12 项告警规则独立开关，盘前和盘中缺报检查默认关闭 |

## 4. 反向代理与 HTTP 访问边界

- 允许局域网或内网隧道使用明文 HTTP（如 `http://192.168.1.10:58765`），网页会展示明文传输提示且会话 Cookie 不启用 `Secure` 标志；公网访问请务必使用 HTTPS 反向代理。
- 置于 Nginx/Caddy 反代之后时，建议透传真实 `Host`（如 `proxy_set_header Host $host;`），或在 `.env` 中启用 `TRUST_PROXY_HEADERS=1` 以采信 `X-Forwarded-Host` / `X-Forwarded-Proto` / `X-Forwarded-For`。
- 若误配访问地址导致自锁或忘记密码，可在宿主机执行救援命令：
  ```sh
  docker compose exec app python -m backend.cli reset-origin --origin https://desk.example.com
  docker compose exec app python -m backend.cli reset-password
  ```

## 5. 旧版本平滑升级（`0001–0005` / `main 0006–0007` / 功能分支 `0006`）

当前 Alembic Head 为 `0018_oauth_access_scope`。从 0014 起依次增加发布中心（0015）、行情来源（0016）、行情补全任务（0017）与 OAuth 实际访问权限记录（0018）。从 v1.1.9 至 v1.1.11 升级到 [v1.1.12](V1_1_12.md) 无需新迁移。从 0012 升级会新增日历来源和日线补充表，给交易记录增加证券类型和行业字段，保留已有授权和凭据。从 0011 升级新增[持仓快照与分级权限](MCP_PORTFOLIO.md)，旧令牌保持仅投递。从 0010 升级保留现有归档和授权，为投递记录增加[报告时段](MARKET_SESSIONS.md)。从 0009 升级保留现有授权，增加授权事件、历史测试版本标记和投递记录分区。升级后请核对[测试归档与迁移预览](RELIABLE_REPORTS.md)。

1. **升级前自动保护**：执行迁移前自动使用 SQLite Online Backup API 生成一致性备份（0017 库使用 `.pre-0018-*.bak`，0016 库使用 `.pre-0017-*.bak`，0015 库使用 `.pre-0016-*.bak`，0014 库使用 `.pre-0015-*.bak`，0013 库使用 `.pre-0014-*.bak`，0012 库使用 `.pre-0013-*.bak`，0011 库使用 `.pre-0012-*.bak`，0010 库使用 `.pre-0011-*.bak`，0009 库使用 `.pre-0010-*.bak`，0008 库使用 `.pre-0009-*.bak`，更早的版本使用 `.pre-0008-*.bak`），并执行完整性与外键校验。
2. **从 `0001–0005`（旧环境变量版）升级**：在 `.env` 补充 `FINANCEDESK_MASTER_KEY` 后启动，首次升级自动把旧环境变量中的管理员哈希、WebDAV、通知、监控与旧 MCP Bearer 令牌一次性导入加密配置中心，此后以 SQLite 为唯一真相源。
3. **从 `main` 的 `0006_settings` / `0007_mcp_tokens` 升级**：保留原 `<db>.settings-key` 文件并配置新 `FINANCEDESK_MASTER_KEY`；`0008` 迁移自动使用 `.settings-key` 解密旧 `system_settings` 并用新主密钥重加密写入 `admin_users` / `app_settings`，同时将旧 `mcp_tokens` 无损转换至新表（保留令牌哈希、吊销状态、有效期与时间戳，旧无前缀令牌标注 `legacy` 绝不伪造明文）。若 `.settings-key` 或 `FINANCEDESK_MASTER_KEY` 缺失/解密失败，迁移立即报错回滚，绝不静默重置。
