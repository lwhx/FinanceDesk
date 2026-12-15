# 镜像发布、安装及升级

## 发布条件

三种发布方式共用 FinanceDesk Release 工作流，均先执行完整 CI（Python 测试、前端构建、迁移备份、Compose 单容器首次初始化、MCP 投递/权限/重启持久化）。main 更新直接由发布工作流复用 CI，不重复启动独立 CI push 任务；feat 分支和 PR 仍独立测试，不向 GHCR 发布。

| 触发方式 | 镜像标签 | GitHub Release |
| --- | --- | --- |
| push / 合并到 main | latest | 不创建 |
| push 精确版本标签 vX.Y.Z | 对应版本标签 | 创建 |
| Actions 手动运行（main，输入 latest） | latest | 不创建 |
| Actions 手动运行（main，输入与源码一致的 vX.Y.Z） | 对应版本标签 | 验证通过后创建 Git Tag 和 Release |

手动操作：Actions → FinanceDesk Release → Run workflow，选择 main，输入 latest 或实际源码版本（例如 v0.1.0）。正式版本必须与 backend/__init__.py、frontend/package.json 一致；提交须属于 main 历史。手动发布由 Actions 使用 GITHUB_TOKEN 创建缺失的 Git Tag，无须本地 Git；GITHUB_TOKEN 创建的标签不会额外触发另一轮发布。已有 Git Tag 必须指向相同提交，不强制移动标签。

原有 Git Tag 推送方式仍可使用。CI 通过后构建 linux/amd64、linux/arm64 候选镜像，以独立 build-提交SHA-运行ID-尝试次数 标签推送 GHCR，验证 manifest，并分别运行 AMD64 和 QEMU ARM64 候选容器检查依赖、迁移和备份。只有全部成功后才提升同一摘要到目标标签。latest 串行发布，提升前检查 main 是否仍为该提交，过期运行跳过提升；固定版本拒绝覆盖不同摘要。正式 Release 附部署压缩包和 SHA-256 校验文件，不额外更新 latest。

仓库 Actions 和 GHCR 包权限须允许发布。首次创建的包可能是私有的，即使源码公开；如需免登录拉取，由所有者在 GitHub Packages 设置确认可见性，否则用有读取权限的账号 docker login ghcr.io。AMD64 端到端与 ARM64 QEMU 迁移/备份验证不等于真实 ARM64 VPS 验收。候选标签可能在失败后保留。若镜像提升成功但 Release 创建失败，优先仅重跑失败的 release job；不同摘要冲突须人工核对，不强制覆盖。

前端依赖通过 CI 实际生成的 frontend/package-lock.json 固定，CI 与 Docker 使用 npm ci；前端构建阶段在构建宿主平台运行，静态产物供两个目标架构共用。Python 运行依赖固定在 backend/requirements.lock.txt，测试依赖见 backend/requirements-dev.txt，基础镜像固定为 CI 已使用的摘要。锁文件不是带哈希的供应链证明；更新依赖或基础镜像需重新运行 CI 及多架构验证。

## 首次部署

从 main 下载 docker-compose.yml（正式 Release 时可使用附带的部署压缩包）。默认 FINANCEDESK_IMAGE=ghcr.io/lwhx/financedesk:latest，生产建议使用已核验的固定版本或摘要。私有包需先 docker login ghcr.io。

```sh
docker compose pull
docker compose up -d --wait
docker compose exec app python -m backend.cli setup-code
```

在浏览器输入一次性安装授权码，创建账号密码。MCP、WebDAV、通知与监控在管理后台配置，均不需要重启容器。公网 HTTPS 反代仅需在 Compose 可选环境变量 WEB_ORIGIN 配置准确的访问源；默认本机回环地址。参见 QUICKSTART.md 与 SETTINGS.md。

正式版本可下载 financedesk-deploy.tar.gz 及 .sha256，通过 `sha256sum -c financedesk-deploy.tar.gz.sha256` 验证后解包；根据 Release 确认镜像摘要或版本并设置 FINANCEDESK_IMAGE。不要在生产库导入演示数据。

## 升级

保留同一 Compose 项目名、原 .env 及数据卷，先读新版本发布说明，检查新旧数据库兼容性；旧双容器迁移先按 SETTINGS.md 的顺序导入环境配置：

1. 在旧版本运行期间使用 WebDAV 已验证备份或本地一致性备份；把本地备份安全保存到异机，并保留旧镜像引用与配置。确认可恢复，而不仅是备份命令返回成功。
2. 暂停 Dot 的投递。进入维护窗口，停止当前 app（旧双容器部署也停止 mcp）。备份配置文件；只更新经过审核的 Compose 配置、deploy 文件和 FINANCEDESK_IMAGE，不覆盖现有 .env。备份独立配置主密钥；切勿删除或重新创建 archive 卷。
3. `docker compose pull app`，然后 `docker compose up -d --no-build --wait`。app 启动时执行 Alembic 迁移，确认健康检查、登录、历史报告、MCP 测试均正常后恢复 Dot 投递。
4. 不执行 `docker compose down -v`，不删除 archive 卷，不将新版本数据库直接交给旧镜像。迁移不可逆时，回滚须先停止服务，用升级前已验证备份离线恢复数据库，再恢复旧配置与镜像；保留失败后的数据库副本，必要时人工核对升级后新增数据。具体恢复见 WEBDAV_BACKUP.md。

## 上线验收

- 用实际账号核对 Web 登录、会话失效、原日报与版本链接，验证长历史的日期筛选及个股分页。
- 验证完整交易日历和真实日报投递；测试相同报告重复投递、补更冲突及已核实状态降级拒绝。
- 在真实 WebDAV 目标验证 PUT/MOVE/GET、密文校验、独立恢复文件；离线保存加密密钥。
- 配置实际 Server酱/Telegram 通道并接收测试通知（默认关闭外部发送）。
- 实际验证 Dot 在 20:30 的计划任务授权、审批、续期、错误重试及链接；验证前保留原日报交付。
- 检查磁盘空间、服务重启持久化；使用独立监控检测整台 VPS 宕机。

本程序不进行证券交易或自动查询行情。未完成的 OAuth、完整公司行为/组合回测、生产库自动恢复等边界参见 QUICKSTART.md。
