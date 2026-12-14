# WebDAV 自动备份与恢复

FinanceDesk 使用 SQLite Online Backup API 生成一致性快照（包括已提交的 WAL 页），验证数据库完整性，然后用独立的 AES-256-GCM 密钥加密。仅密文上传到专用 WebDAV 目录；以随机临时文件 PUT、MOVE 发布，随后 GET 完整文件并校验大小及 SHA-256。未验证成功的任务不计为成功，不清理历史备份。整个过程不访问行情接口。

## 配置

1. 在 WebDAV 服务中建立专用目录（例如 FinanceDesk-backups），使用仅对该目录有权限的账号。支持 HTTPS、Basic Auth、PUT、MOVE、GET、DELETE；配置自动保留策略时还需 PROPFIND Depth:1。不同 WebDAV 实现的兼容性须实测。
2. 用本地镜像生成独立 32 字节加密密钥：
   ```sh
   docker compose build app
   docker compose run --rm --no-deps app python -m backend.webdav_backup keygen
   ```
   将输出离线另存一份。丢失密钥无法恢复；不要只把密钥放在备份目标或 GitHub。
3. 编辑 VPS 上的 .env（权限 600）：

   ```dotenv
   WEBDAV_BACKUP_ENABLED=1
   WEBDAV_URL=https://dav.example.com/dav/FinanceDesk-backups/
   WEBDAV_USERNAME=your-user
   WEBDAV_PASSWORD='your-password'
   WEBDAV_BACKUP_KEY=your-generated-key
   WEBDAV_BACKUP_TIME=03:00
   WEBDAV_KEEP=0
   WEBDAV_TIMEOUT=60
   ```
   URL 必须是已经存在的 HTTPS 集合，禁止内嵌账号、密码、查询字符串。禁止跳过 TLS 证书校验。配置仅注入 app，不注入 MCP，不通过前端或 API 返回密钥。密码有特殊字符时按 Compose .env 单引号规则配置。
4. 应用配置及数据库迁移：
   ```sh
   docker compose up -d --build app mcp
   ```
   如果使用已发布镜像，请按照对应镜像升级文档操作。

## 日常使用

- 登录 Web 看板 → 系统管理 → WebDAV 自动备份。查看状态、最近 50 条执行记录，点击立即备份。
- 自动在北京时间每天 03:00 后检查，当日未成功时执行；失败后间隔至少 15 分钟重试，每个自然日最多 3 次自动尝试。周末、节假日也备份；停机错过时间，恢复运行后补做当日任务。不补跑已经过去的日期。
- 只有一个备份任务可运行，进程异常中断后将未完成记录标为失败，继续按重试规则处理。手动任务不消耗自动重试次数。自动调度依附 app 进程；app 停止时不运行。
- 默认 WEBDAV_KEEP=0，绝不自动删除远端文件。若明确需要保留最近 30 份，设置 WEBDAV_KEEP=30。只有新的完整备份已经验证后，才清理本机数据库中记录为成功的旧备份；不会删除目录内其他文件或未知备份。保留策略失败单独记录警告，不改变已成功备份的状态。
- 中断可能遗留随机 .uploading 临时文件或未验证的最终文件；检查后人工清理，不能把未验证文件当成成功备份。
- 日志只记录时间、状态、文件名、大小、SHA-256、稳定错误码，不记录账号密码、远端响应正文或持仓数据。
- 本地快照和密文只在私有临时目录内存在，正常完成或失败后删除；进程被强杀可能遗留私有临时目录。建议留出至少数据库大小三倍的可用磁盘，必要时在 app 停止后人工清理 .financedesk-backup-*。
- 手工触发（与自动任务使用同一把文件锁）：
  ```sh
  docker compose exec app python -m backend.webdav_backup run
  ```

## 恢复演练

恢复命令不会直接修改运行中的数据库。

```sh
docker compose exec app python -m backend.webdav_backup list
docker compose exec app python -m backend.webdav_backup restore \
  --name financedesk-v1-YYYYMMDDTHHMMSSZ-xxxxxxxxxxxxxxxxxxxxxxxx.sqlite3.enc \
  --output /backups/restored.sqlite3
```

程序先下载密文，校验 GCM 认证标签，检查受支持的 Alembic 版本、对应表及字段、日报最新版本指针、SQLite 完整性及外键，清除历史登录会话，并将旧备份中尚未发送或发送中的通知标记为过期，避免恢复后自动重发，再生成权限受限的独立恢复文件。目标必须不存在。认证失败、密文损坏或错误数据库不会产生可用恢复文件。历史加密密钥需要与目标备份匹配。

实际恢复生产库需要维护窗口：先暂停 Dot 投递并停止 app/mcp，保存当前数据库及 WAL/SHM 一致性备份，确认恢复文件版本不高于目标程序。再使用明确挂载相同 archive、backups 卷的维护容器，在 app 停止期间复制恢复文件到 /data/financedesk.sqlite3，并移走旧 WAL/SHM 文件；确保所有者 UID 10001、权限 600。重新启动 app 后 Alembic 执行必要迁移，检查报告日期、版本、持仓及备份状态，再恢复 Dot 投递。不要在运行中覆盖 SQLite 文件。保留原库直至验证通过。

当前版本不提供网页直接恢复或覆盖数据库的按钮，以避免误操作；已支持可选的本地监控通知，整机宕机仍需独立外部监测。自动备份不能代替恢复演练。WebDAV 端点与真实账户必须上线前实测，CI 使用模拟 WebDAV 服务。
