# 镜像发布、安装及升级

## 发布条件

三种发布方式共用 FinanceDesk Release 工作流，均先执行完整 CI（Python 测试、前端构建、迁移备份、Compose 单容器同端口 MCP 投递/权限/重启持久化）。main 更新直接由发布工作流复用 CI，不重复启动独立 CI push 任务；feat 分支和 PR 仍独立测试，不向 GHCR 发布。

| 触发方式 | 镜像标签 | GitHub Release |
| --- | --- | --- |
| push / 合并到 main | latest | 不创建 |
| push 精确版本标签 vX.Y.Z | 对应版本标签 | 创建 |
| Actions 手动运行（main，输入 latest） | latest | 不创建 |
| Actions 手动运行（main，输入与源码一致的 vX.Y.Z） | 对应版本标签 | 验证通过后创建 Git Tag 和 Release |

手动操作：Actions → FinanceDesk Release → Run workflow，选择 main，输入 latest 或实际源码版本（例如 v1.0.0）。正式版本必须与 backend/__init__.py、frontend/package.json 一致；提交须属于 main 历史。手动发布由 Actions 使用 GITHUB_TOKEN 创建缺失的 Git Tag，无须本地 Git；GITHUB_TOKEN 创建的标签不会额外触发另一轮发布。已有 Git Tag 必须指向相同提交，不强制移动标签。

原有 Git Tag 推送方式仍可使用。CI 通过后构建 linux/amd64、linux/arm64 候选镜像，以独立 build-提交SHA-运行ID-尝试次数 标签推送 GHCR，验证 manifest，并分别运行 AMD64 和 QEMU ARM64 候选容器检查依赖、迁移和备份。只有全部成功后才提升同一摘要到目标标签。latest 串行发布，提升前检查 main 是否仍为该提交，过期运行跳过提升；固定版本拒绝覆盖不同摘要。正式 Release 附部署压缩包和 SHA-256 校验文件，不额外更新 latest。

仓库 Actions 和 GHCR 包权限须允许发布。首次创建的包可能是私有的，即使源码公开；如需免登录拉取，由所有者在 GitHub Packages 设置确认可见性，否则用有读取权限的账号 docker login ghcr.io。AMD64 端到端与 ARM64 QEMU 迁移/备份验证不等于真实 ARM64 VPS 验收。候选标签可能在失败后保留。若镜像提升成功但 Release 创建失败，优先仅重跑失败的 release job；不同摘要冲突须人工核对，不强制覆盖。

前端依赖通过 CI 实际生成的 frontend/package-lock.json 固定，CI 与 Docker 使用 npm ci；前端构建阶段在构建宿主平台运行，静态产物供两个目标架构共用。Python 运行依赖固定在 backend/requirements.lock.txt，测试依赖见 backend/requirements-dev.txt，基础镜像固定为 CI 已使用的摘要。锁文件不是带哈希的供应链证明；更新依赖或基础镜像需重新运行 CI 及多架构验证。

## 使用 main 最新镜像（latest 发布成功后）

从 main 获取 `docker-compose.yml`、`.env.example` 与 `scripts/`。仅需生成唯一主加密密钥 `FINANCEDESK_MASTER_KEY` 写入 `.env`，并设置：

```dotenv
FINANCEDESK_IMAGE=ghcr.io/lwhx/financedesk:latest
```

```sh
docker pull ghcr.io/lwhx/financedesk:latest
docker run --rm ghcr.io/lwhx/financedesk:latest python -m backend.cli keygen
bash scripts/init_dirs.sh
docker compose pull
docker compose up -d --no-build --wait
```

启动后在浏览器打开首次安装向导创建管理员账号、设置时区与访问地址，并在网页「系统管理」中管理 MCP 动态令牌、WebDAV 备份及通知渠道。已有部署升级前备份并保留旧摘要。latest 可变，不自动更新 VPS 已运行容器，生产建议固定正式版本或摘要。

## VPS 首次安装（正式版本发布成功后）

1. 从 GitHub Releases 下载对应版本的 financedesk-deploy.tar.gz 和 .sha256。将它们放入新建的专用目录，执行：

```sh
sha256sum -c financedesk-deploy.tar.gz.sha256
tar -xzf financedesk-deploy.tar.gz
cp .env.example .env
chmod 600 .env
```

2. 如果镜像需要认证，先交互式执行 `docker login ghcr.io`。从 Release 页面确认正确的镜像标签或 digest，再拉取镜像。下面以 v1.1.11 为例，发布后可使用对应标签。

```sh
docker pull ghcr.io/lwhx/financedesk:v1.1.11
docker run --rm ghcr.io/lwhx/financedesk:v1.1.11 python -m backend.cli keygen
```

把输出的主密钥填入 `.env` 的 `FINANCEDESK_MASTER_KEY`（公网首次部署建议额外设置 `FINANCEDESK_SETUP_TOKEN` 防抢注，初始化完成后可删除）。设置 `FINANCEDESK_IMAGE=ghcr.io/lwhx/financedesk:v1.1.11`（生产可选用 Release 标明的完整 digest 固定镜像）。实际密钥和令牌不进入仓库、报告或聊天。

3. 初始化宿主机目录权限并使用预构建镜像运行，不在 VPS 上编译：

```sh
bash scripts/init_dirs.sh
docker compose pull
docker compose up -d --no-build --wait
docker compose ps
```

默认单容器仅绑定回环地址 `127.0.0.1:18765`（Web 与 `/mcp` 共用同一端口与同一域名），数据库与备份持久化在部署目录的 `./data` 与 `./backups`（属主 `10001:10001`、权限 `0700`）。公网访问建议通过自有 HTTPS 反向代理统一转发，并禁止暴露 `/internal/` 路径。详见 `QUICKSTART.md`。真实数据入库前使用独立测试环境完成端到端验证，不在生产库导入演示样稿。

## 升级

请先查看 [v1.1.11 升级与验收](V1_1_11.md)。固定版本和 latest 均会校验两种架构的网页文件及服务端提交号。

从 v1.0.2 或 v1.0.3 可直接升级到 [v1.1.0 自动发布中心](V1_1_0.md)。升级前确认备份可用，数据库将升级至 0015。

从 v1.0.2 升级请查看 [v1.0.3 复检与版本诊断](V1_0_3.md)。

从 v1.0.1 升级请查看 [v1.0.2 通知配置与验收步骤](V1_0_2.md)。

从 v1.0.0 升级请先查看 [v1.0.1 维护说明](V1_0_1.md)。

从 v0.4.0 升级前请查看 [v1.0.0 的数据库变更、授权范围与验收步骤](V1.md)。

保留同一 Compose 项目名、原 `.env`（含 `FINANCEDESK_MASTER_KEY`）及历史数据，先读新版本发布说明，检查新旧数据库兼容性：

1. 在旧版本运行期间使用 WebDAV 已验证备份或本地一致性备份；把本地备份安全保存到异机，并保留旧镜像引用与配置。确认可恢复，而不仅是备份命令返回成功。
2. 暂停 Dot 的投递。进入维护窗口，停止现有容器（`docker compose stop`）。备份配置文件；只更新经过审核的 Compose 配置、脚本和 `FINANCEDESK_IMAGE`，不覆盖现有 `.env`。
3. 若从旧版 Docker 命名卷（`financedesk_archive`、`financedesk_backups`）升级到宿主机相对路径挂载，先执行迁移脚本（自动先做一致性备份、保留权限与旧卷、不覆盖已有目标数据）：
   ```sh
   bash scripts/migrate_volumes.sh --project financedesk
   ```
4. `docker compose pull`，然后 `docker compose up -d --no-build --wait --remove-orphans`（自动清理旧版已废弃的独立 `mcp` 容器）。`app` 启动时执行 Alembic 迁移，确认健康检查、登录、历史报告、MCP 网关状态均正常后恢复 Dot 投递。确认无误后再按需手工清理旧命名卷。
5. 不删除 `./data` 目录或旧 `archive` 卷，不将新版本数据库直接交给旧镜像。迁移不可逆时，回滚须先停止服务，用升级前已验证备份离线恢复数据库，再恢复旧配置与镜像；保留失败后的数据库副本，必要时人工核对升级后新增数据。具体恢复见 `WEBDAV_BACKUP.md`。

## 上线验收

- 用实际账号核对 Web 登录、会话失效、原日报与版本链接，验证长历史的日期筛选及个股分页。
- 按[三时段日报验收](MARKET_SESSIONS.md)核对盘前、盘中、盘后的版本隔离和告警开关。
- 验证完整交易日历和真实日报投递；测试相同报告重复投递、补更冲突及已核实状态降级拒绝。
- 在真实 WebDAV 目标验证 PUT/MOVE/GET、密文校验、独立恢复文件；离线保存加密密钥。
- 配置实际 Server酱/Telegram 通道并接收测试通知（默认关闭外部发送）。
- 实际验证 Dot 在 20:30 的计划任务授权、审批、续期、错误重试及链接；验证前保留原日报交付。
- 检查磁盘空间、服务重启持久化；使用独立监控检测整台 VPS 宕机。

本程序不进行证券交易或自动查询行情。ChatGPT OAuth 部署验收、完整公司行为/组合回测、生产库自动恢复等边界参见 QUICKSTART.md。
