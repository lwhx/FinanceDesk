# FinanceDesk v1.0.0 · ChatGPT Pro OAuth

## 升级与配置

1. 升级前保存可恢复的数据库备份和原有 `FINANCEDESK_MASTER_KEY`。沿用原 Compose 配置、端口和数据目录，无新增必填环境变量。容器启动会执行 Alembic 升级，旧版 0008 数据库会先生成一份 `.pre-0009-*.bak`。从 0009 升级会生成 `.pre-0010-*.bak` 并保留现有连接，原 Bearer Token 继续有效。从 0010 升级生成 `.pre-0011-*.bak`。从 0011 升级生成 `.pre-0012-*.bak`。从 0012 升级生成 `.pre-0013-*.bak`，保留全部授权范围。已配置 OAuth 的实例无需重新生成密钥，三个时段共用原有写入授权。
2. 在「系统管理 → 基础设置」保存公网 HTTPS 访问地址，例如 `https://desk.example.com`，不加路径。反向代理透传 Host，转发 `/.well-known/`、`/oauth/`、`/mcp` 和网页到同一实例。不要缓存这些请求，不记录授权查询串、表单、Cookie、Authorization 或响应正文。禁止对外转发 `/internal/`。仅在可信代理覆盖转发头时设置 `TRUST_PROXY_HEADERS=1`。
3. 进入「系统管理 → MCP 服务」，启用 MCP。在「ChatGPT Pro · OAuth 授权」确认回调地址，输入本站管理员密码，点击「启用并生成密钥」。保存仅显示一次的 Client Secret。无需复用行情服务密钥。
4. 在 ChatGPT 创建 MCP 连接，选择 OAuth 和预先注册的客户端，填写下表。若管理页面显示专属回调地址，按其完整地址更新后使用新生成的密钥。
5. 浏览器跳转至本站授权页，核对域名和本次请求的权限，在本站输入 FinanceDesk 管理员密码并确认。初始权限只显示 `publish_daily_report`。需要读取或同步时，先按[权限表](MCP_PORTFOLIO.md)选择并保存新连接默认权限，再重新授权。登录密码只在本站使用。

| 参数 | 值 |
| --- | --- |
| MCP Server URL | `https://desk.example.com/mcp`，替换域名 |
| Client ID | `financedesk-chatgpt` |
| Client Secret | 后台新生成的独立密钥 |
| 默认回调 | `https://chatgpt.com/connector_platform_oauth_redirect` |
| 专属回调 | 可配置一个精确的 `https://chatgpt.com/connector/oauth/{callback_id}` |
| Scope | 初始值为 `reports.write`，可按需选择权限并附加 `offline_access` |

## 授权和续期

- 在「系统管理 → MCP 服务」输入管理员密码，点击「保存默认权限」即可变更新连接的发现提示及未指定 scope 时的默认值。客户端明确请求 scope 时，授权页会列出实际请求，请核对后再确认。保存默认值不会重置密钥、撤销旧授权或升级已有权限。续期不能请求超过首次兑换所得的权限。撤销请使用「OAuth 续期记录」中对应的操作。

- 仅内嵌网关提供 OAuth。受保护资源元数据位于 `/.well-known/oauth-protected-resource/mcp` 和不带 /mcp 的根路径。授权服务器元数据位于 `/.well-known/oauth-authorization-server`。签发方取基础设置中的访问地址或强制覆盖地址，资源固定为该地址加 `/mcp`。授权回调带原始 state 和 iss。
- `GET /oauth/authorize` 使用授权码流程，强制 PKCE S256。表单与浏览器绑定，有效 10 分钟。授权码有效 120 秒且只能使用一次。
- `POST /oauth/token` 接受 URL 编码表单，支持 client_secret_basic 和 client_secret_post。首次交换返回 access_token、expires_in、refresh_token、scope 和 token_type。访问令牌有效 3600 秒。
- 客户端使用 `grant_type=refresh_token`、原 refresh_token 和客户端身份凭据发起刷新。成功后签发新访问令牌，将原刷新令牌的有效期延长至本次刷新后 90 天，允许网络重试。超过 90 天未刷新需重新授权。客户端决定刷新时机，服务端不会定时主动连接 ChatGPT。原手动创建的 Bearer Token 仍遵循自己的到期时间。
- `POST /oauth/revoke` 使用相同客户端认证，提交有效的访问或刷新令牌作为 token，撤销这次授权的全部凭据。密钥与令牌在数据库中仅保存摘要。停用 OAuth 或重置密钥会撤销全部 OAuth 授权。MCP 总开关只暂停服务，重新开启后未过期的凭据仍有效。
- 更改域名后重置密钥并重新连接。通过 WebDAV 恢复流程生成的数据库会清空 OAuth 注册及令牌，防止恢复已撤销的授权。直接替换原始 SQLite 快照时应先隔离外部访问，重置 OAuth 密钥并检查原有 Bearer Token 后再对外开放。

## 续期记录和告警

在「系统管理 → MCP 服务 → OAuth 续期记录」按授权查看访问令牌和刷新令牌的剩余时间、最近访问及刷新时间。可单独撤销一项连接。事件记录最多保留 2,000 条，页面展示最近 30 条，刷新计数基于当前密钥在保留窗口内的记录。升级前未记录的时间显示为「—」。日志仅记录事件、时间、授权标识和错误码等元数据。

系统健康监控会检查已通过客户端验证的连续刷新失败、剩余刷新期限和过期状态。外发通知沿用[监控与通知](MONITORING.md)设置。查看记录需登录，MCP 不提供读取授权日志的工具。

## 上线验收

- 未授权访问 /mcp 应返回 401，启用 OAuth 后 WWW-Authenticate 包含 resource_metadata。元数据 404 时检查 MCP 总开关、OAuth 状态、配置域名和代理路径。
- 在独立测试库导入示例交易日历，通过 ChatGPT 预检再投递带测试标记的示例报告。核对投递记录来源为 ChatGPT OAuth，测试归档版本为 V1。超过 1 小时再投递相同内容，应返回 duplicate。检查对应授权的最近刷新时间及成功事件，单靠去重结果无法确认续期。检查客户端是否要求重新登录或人工确认。
- 如返回 invalid_grant，检查授权码是否过期或已使用、PKCE、回调地址和刷新令牌有效期。invalid_client 表示客户端 ID 或密钥不正确。切换到无人值守任务前，另行验证实际任务权限、审批和重试，保留现有交付方式。
- 本地验证可运行 `python -m pytest -q tests/test_oauth.py tests/test_mcp_portfolio.py`。覆盖模拟客户端和 SQLite，不涉及真实 ChatGPT 账号或持仓。
