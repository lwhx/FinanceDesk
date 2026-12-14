# 镜像发布、安装及升级

## 发布条件

本仓库在 main/feat 分支和 PR 运行 CI，包括 Python 测试、前端类型检查及生产构建、数据库迁移和备份、实际 Compose 双容器的 MCP 协议与授权测试、服务重启后的数据持久化验证。

发布流程由精确版本标签（例如 v0.1.0）触发：校验标签版本与 backend/__init__.py、frontend/package.json 一致，确认提交属于 main 历史；重新运行完整 CI，成功后构建并推送 linux/amd64、linux/arm64 镜像到 GHCR，校验远端多架构 manifest，最后创建 GitHub Release 及部署压缩包和 SHA-256 校验文件。候选多架构镜像先以 build-提交SHA 推送到 GHCR，校验 manifest 后分别实际运行 AMD64 与 QEMU ARM64 容器，验证 Python 依赖、数据库迁移和备份；全部通过后将同一摘要提升至版本标签。拒绝覆盖指向其他摘要的已有版本标签；默认不更新 latest。没有标签就不会发布。

维护者须在 PR 合并、main CI 通过、审核发布范围后再创建标签；示例命令（不要重复使用已存在版本标签）：

```sh
git switch main
git pull --ff-only
git tag -a v0.1.0 -m "FinanceDesk v0.1.0"
git push origin v0.1.0
```

仓库 Actions 权限和 GHCR 包权限必须允许发布。私有仓库镜像可能保持私有，请按需使用有 read:packages 权限的账号登录 GHCR。CI 的 AMD64 端到端容器测试及发布候选 ARM64 QEMU 迁移/备份测试不等于在真实 ARM64 VPS 上完成端到端验收。候选标签可能在发布失败后保留；如版本标签已经成功提升但 Release 创建失败，请优先仅重跑失败的 release job，不要强制覆盖已有标签。若发现标签指向不同摘要，须人工核对并使用新的版本号。

前端依赖通过 CI 实际生成的 frontend/package-lock.json 固定，CI 与 Docker 使用 npm ci；前端构建阶段在构建宿主平台运行，静态产物供两个目标架构共用。Python 运行依赖固定在 backend/requirements.lock.txt，测试依赖见 backend/requirements-dev.txt，基础镜像固定为 CI 已使用的摘要。锁文件不是带哈希的供应链证明；更新依赖或基础镜像需重新运行 CI 及多架构验证。

## VPS 首次安装（发布成功后）

1. 从 GitHub Releases 下载对应版本的 financedesk-deploy.tar.gz 和 .sha256。将它们放入新建的专用目录，执行：

```sh
sha256sum -c financedesk-deploy.tar.gz.sha256
tar -xzf financedesk-deploy.tar.gz
cp .env.example .env
chmod 600 .env
```

2. 如果镜像需要认证，先交互式执行 `docker login ghcr.io`。从 Release 页面确认正确的镜像标签或 digest，再拉取镜像。下列为首个预定版本的示例，须等对应 Release 实际创建后才能使用：

```sh
docker pull ghcr.io/lwhx/financedesk:v0.1.0
docker run --rm -it ghcr.io/lwhx/financedesk:v0.1.0 python -m backend.cli hash-password
openssl rand -hex 32
openssl rand -hex 32
```

把输出的密码哈希及两个不同的随机令牌分别填入 .env 的 ADMIN_PASSWORD_HASH、MCP_INTERNAL_TOKEN、MCP_BEARER_TOKEN。设置 FINANCEDESK_IMAGE=ghcr.io/lwhx/financedesk:v0.1.0（生产可选用 Release 标明的完整 digest 固定镜像），以及准确的 WEB_ORIGIN。实际密码和令牌不进入仓库、报告或聊天。

3. 使用预构建镜像运行，不在 VPS 上编译：

```sh
docker compose pull app mcp
docker compose up -d --no-build --wait
docker compose ps
```

默认 Web 和 MCP 均仅绑定回环地址，数据库使用持久化 named volume archive。Web 建议 SSH 隧道、内网或 HTTPS 反向代理；绝不能将 /internal/ 暴露给公网。公网 MCP 需单独配置 HTTPS、域名与 MCP_ALLOWED_HOSTS，静态令牌连接尚不代表 ChatGPT OAuth 或 Dot 无人值守投递已验证。详见 QUICKSTART.md。真实数据入库前使用独立测试环境完成端到端验证，不在生产库导入演示样稿。

## 升级

保留同一 Compose 项目名、原 .env 及数据卷，先读新版本发布说明，检查新旧数据库兼容性：

1. 在旧版本运行期间使用 WebDAV 已验证备份或本地一致性备份；把本地备份安全保存到异机，并保留旧镜像引用与配置。确认可恢复，而不仅是备份命令返回成功。
2. 暂停 Dot 的投递。进入维护窗口，停止 app、mcp。备份配置文件；只更新经过审核的 Compose 配置、deploy 文件和 FINANCEDESK_IMAGE，不覆盖现有 .env。版本间若有新增环境变量，逐项合并。
3. `docker compose pull app mcp`，然后 `docker compose up -d --no-build --wait`。app 启动时执行 Alembic 迁移，确认健康检查、登录、历史报告、MCP 测试均正常后恢复 Dot 投递。
4. 不执行 `docker compose down -v`，不删除 archive 卷，不将新版本数据库直接交给旧镜像。迁移不可逆时，回滚须先停止服务，用升级前已验证备份离线恢复数据库，再恢复旧配置与镜像；保留失败后的数据库副本，必要时人工核对升级后新增数据。具体恢复见 WEBDAV_BACKUP.md。

## 上线验收

- 用实际账号核对 Web 登录、会话失效、原日报与版本链接，验证长历史的日期筛选及个股分页。
- 验证完整交易日历和真实日报投递；测试相同报告重复投递、补更冲突及已核实状态降级拒绝。
- 在真实 WebDAV 目标验证 PUT/MOVE/GET、密文校验、独立恢复文件；离线保存加密密钥。
- 配置实际 Server酱/Telegram 通道并接收测试通知（默认关闭外部发送）。
- 实际验证 Dot 在 20:30 的计划任务授权、审批、续期、错误重试及链接；验证前保留原日报交付。
- 检查磁盘空间、服务重启持久化；使用独立监控检测整台 VPS 宕机。

本程序不进行证券交易或自动查询行情。未完成的 OAuth、完整公司行为/组合回测、生产库自动恢复等边界参见 QUICKSTART.md。
