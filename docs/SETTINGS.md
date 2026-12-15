# 网页配置中心、安装及旧部署迁移

## 新安装（单容器）
默认 Compose 仅需镜像、端口、数据卷，WEB_ORIGIN 是可选部署参数。启动 `docker compose up -d --wait` 后执行 `docker compose exec app python -m backend.cli setup-code`，在首次安装页面输入服务器授权码及管理员账号密码。授权码在初始化成功后永久失效，初始状态不开放匿名管理员注册，也不接受 MCP 投递。密码至少10字符，账号密码由网页管理；保存后注销所有会话。

WEB_ORIGIN 必须准确匹配实际浏览器访问源，公网需 HTTPS；不可随意从 Host/转发头信任未知域名。此部署安全参数保留在 Compose 或可选 .env。财经交易日历与报表时区固定 Asia/Shanghai，不能随意改变交易日口径。

## 旧部署升级（重要）
如果已部署旧版双容器且业务配置都在 .env，**不要直接用新 Compose 替换并启动**，否则旧环境配置无法自动导入。

1. 暂停 Dot、停止旧 app/mcp，保存原 Compose、.env、SQLite 一致性备份和旧镜像。保留原项目名 financedesk 与 archive/backups 卷。
2. 使用新版本附带的 docker-compose.legacy.yml 和原 .env 启动新镜像一次（仅为迁移；不要长期使用）。例如 `docker compose -p financedesk --env-file .env -f docker-compose.legacy.yml pull app mcp`，再 `docker compose -p financedesk --env-file .env -f docker-compose.legacy.yml up -d --wait app mcp`。如旧部署原来在 Compose 内填写明文环境变量，应先将对应值安全转入迁移环境文件。确保 FINANCEDESK_IMAGE 指向新镜像且旧凭据正确。
3. 迁移新增 0006_settings、0007_mcp_tokens，首次自动导入旧管理员、WebDAV、监控、通知、MCP bearer。登录核对网页设置及数据，独立保存配置主密钥和备份加密密钥。数据库配置一旦创建，后续环境变量不覆盖。
4. 将 MCP 外部地址调整为新 app 的 /mcp，关闭旧双容器兼容入口，迁移或重新创建 Token。停止旧 app/mcp，切换到新 docker-compose.yml（原项目名及数据卷不变），在新部署只保留必要的 WEB_ORIGIN/WEB_PORT/FINANCEDESK_IMAGE，`docker compose up -d --wait --remove-orphans`。已有反代需将原 8081 MCP 目标改为 app 的 8080/mcp。不要执行 down -v。
5. 验证登录、历史日报、备份、通知、MCP 实际调用后再恢复 Dot 定时任务。旧环境文件含敏感信息，离线加密保存用于必要恢复，不能继续提交或暴露。

没有旧部署的用户不使用 docker-compose.legacy.yml。已创建新配置库后旧环境变量不会重复迁移。旧内部桥接独立可吊销，旧静态 bearer 如未曾注入 app 则不能自动导入；迁移完成应关闭桥接并重新生成新 Token。

## 安全与备份
配置值 AES-256-GCM 加密，记录名与修订号作为关联数据；每次写入随机 nonce。配置主密钥在数据库旁 `financedesk.sqlite3.settings-key`（0600），SQLite 快照不包含该文件。务必独立保存加密离线副本（可用 `docker compose cp app:/data/financedesk.sqlite3.settings-key ./financedesk.sqlite3.settings-key` 导出到受保护目录，再限制文件权限并离线加密保存）；跨服务器恢复时将匹配密钥恢复到数据卷并赋予 UID 10001 权限。缺失或错误密钥时拒绝启动，不会自动重置账号。WebDAV 备份密钥是不同密钥。恢复旧数据库应重新创建 MCP Token，已恢复的 Token 与旧桥接凭据全部吊销，旧登录会话和未完成通知不复用。

## 网页设置
- 系统管理 → 管理员与基础设置：账号、密码；访问源与业务时区只读显示。
- 系统管理 → MCP 服务管理：启停、HTTPS /mcp 地址、Token 名称/有效期/复制/吊销/本地鉴权测试。Token 只在创建时显示，存储 SHA-256 哈希。已进入执行的请求可能在吊销后完成。接口仅允许日报投递，不开放持仓或通知。静态 Bearer 不等于 OAuth，实际 Dot 定时授权待验证。
- 系统管理 → WebDAV 备份设置：HTTPS 专用目录、账号、密码、时间、保留、超时、连接测试、立即备份、记录。密钥自动生成或首次导入，管理员密码复核后可查看；已有有效密钥不直接轮换。排队/运行中拒绝切换配置。
- 系统健康 → 监控与通知：监控开关、阈值、截止时间、通道凭据、每日上限、事件选择、测试通知及记录。修改接收者或事件范围时相关旧通知过期。密码与接收者不回显。
- 数据库恢复仍采用离线维护流程，禁止通过网页直接覆盖运行中的库；详见 WEBDAV_BACKUP.md。

以上业务设置保存后即时生效，无需编辑 Compose 或重启。真实 WebDAV、通知供应商、反代及 ChatGPT Dot 仍需部署验收。
