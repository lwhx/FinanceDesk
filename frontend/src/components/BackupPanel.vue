<script setup lang="ts">
import BackupReadiness from './BackupReadiness.vue'
import { stamp as siteStamp } from '../time'
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { NCard, NButton, NTag, NAlert, NInput } from 'naive-ui'
import { api, apiPut } from '../api'

const emit = defineEmits<{ changed: [] }>()

interface Run {
  current_target?: boolean
  id: number
  backup_day: string
  trigger: string
  started_at: number
  finished_at: number | null
  status: string
  filename: string | null
  size_bytes: number | null
  sha256: string | null
  error_code: string | null
  warning_code: string | null
}
interface Status {
  target_verified?: boolean
  enabled: boolean
  configured: boolean
  config_error: string | null
  schedule: string | null
  timezone: string
  keep: number | null
  queued: boolean
  waiting_for_lock?: boolean
  manual_error?: string | null
  manual_cancelled_at?: number | null
  running: boolean
  runs: Run[]
}
interface BackupForm {
  revision?: string
  enabled: boolean
  webdav_url: string
  webdav_username: string
  webdav_password_set: boolean
  encryption_key_set: boolean
  schedule_time: string
  keep: number
  timeout: number
}

const status = ref<Status | null>(null)
const form = ref<BackupForm>({
  enabled: false,
  webdav_url: '',
  webdav_username: '',
  webdav_password_set: false,
  encryption_key_set: false,
  schedule_time: '03:00',
  keep: 0,
  timeout: 60,
})
const passwordInput = ref('')
const keyInput = ref('')
const clearPassword = ref(false)
const generatedKey = ref('')

const remoteFiles = ref<string[]>([])
const loadingRemote = ref(false)
const stagingFile = ref('')
const stagedResult = ref<{ filename: string; staged_path: string; note: string } | null>(null)

const error = ref('')
const notice = ref('')
const saving = ref(false)
const configChanged = ref(false)
const testing = ref(false)
const busy = ref(false)
const queued = ref(false)
const queuedNotice = '手动备份任务已加入队列。'

let timer: ReturnType<typeof setInterval> | undefined
let disposed = false
let loading = false

const names: Record<string, string> = { success: '已验证', failed: '失败', running: '进行中' }
const errorLabels: Record<string, string> = {
  backup_settings_changed: '备份设置已在其他页面更新，请重新载入后核对。',
  invalid_webdav_url: 'WebDAV 地址必须是包含专用目录路径的 HTTPS URL',
  invalid_backup_key: '加密密钥必须是 32 字节 Base64URL 格式',
  invalid_backup_time: '备份时间必须为 HH:MM（如 03:00）',
  incomplete_backup_config: '启用自动备份前须填写完整的 HTTPS 地址、账号、密码和加密密钥',
  invalid_webdav_config: '请先填写完整的 WebDAV HTTPS 地址、账号和密码',
  webdav_password_required_for_new_host: '更换 WebDAV 服务器地址或端口时，必须重新输入密码（禁止跨主机复用旧密码）',
  list_transport_failed: '无法连接到 WebDAV 服务器，请检查网络与地址',
  list_http_401: 'WebDAV 认证失败（401），请检查账号密码',
  list_http_403: 'WebDAV 拒绝访问（403），请检查目录权限',
  list_http_404: 'WebDAV 目标目录不存在（404），请先在远端创建专用目录',
  backup_authentication_failed: '解密失败：当前备份加密密钥与该文件不匹配',
  backup_not_configured:'尚未完成备份配置', backup_busy:'已有备份任务正在执行',
  backup_internal_error:'备份任务异常', interrupted:'备份任务中断',
  database_missing:'未找到数据库文件', snapshot_timeout:'创建快照超时', snapshot_failed:'创建快照失败',
  database_integrity_failed:'数据库完整性检查失败', not_financedesk_database:'无法识别 FinanceDesk 数据库',
  unsupported_backup_schema:'暂不支持此备份数据库版本', invalid_backup_format:'备份格式无效',
  invalid_backup_name:'备份文件名无效', remote_verification_failed:'远端备份校验失败',
  unexpected_content_encoding:'下载内容编码异常', download_timeout:'下载备份超时',
  list_response_too_large:'远端备份列表过大', invalid_list_response:'无法解析远端备份列表',
  retention_current_missing:'远端列表未找到本次备份，已停止清理旧文件',
}

function backupError(code:string) {
  if (code==='verification_storage_failed') return '恢复校验临时目录不可用，请检查磁盘空间和权限。'
  if (Object.hasOwn(errorLabels, code)) return errorLabels[code]
  const failure = /^(upload|download|move|delete|list)_(http_(\d{3})|transport_failed)$/.exec(code)
  if (!failure) return undefined
  const actions:Record<string,string> = { upload:'上传', download:'下载', move:'移动文件', delete:'删除', list:'读取目录' }
  return actions[failure[1]] + (failure[3] ? '失败，HTTP ' + failure[3] : '时连接失败')
}

function fmtErr(e: unknown, fallback: string) {
  const raw = e instanceof Error ? e.message : fallback
  return backupError(raw) ?? raw
}

async function loadSettings() {
  try {
    const data = await api<BackupForm>('/settings/backup')
    if (!disposed) {
      form.value = data
      void history()
      if (configChanged.value) {
        configChanged.value = false
        error.value = passwordInput.value = keyInput.value = ''
        clearPassword.value = false
        remoteFiles.value = []
        stagedResult.value = null
      }
    }
  } catch (e) {
    if (!disposed) error.value = fmtErr(e, '无法加载备份配置')
  }
}

async function refresh() {
  if (loading || disposed) return
  loading = true
  try {
    const data = await api<Status>('/backups')
    if (!disposed) {
      const previous = status.value
      if (previous && (previous.enabled !== data.enabled || previous.target_verified !== data.target_verified ||
        previous.runs[0]?.id !== data.runs[0]?.id || previous.runs[0]?.finished_at !== data.runs[0]?.finished_at)) {
        emit('changed')
      }
      if ((!data.queued || data.waiting_for_lock) && notice.value === queuedNotice) notice.value = ''
      status.value = data
      queued.value = false
    }
  } catch (e) {
    if (!disposed) error.value = fmtErr(e, '无法获取备份状态')
  } finally {
    loading = false
  }
}

async function save(generateKey = false) {
  if (saving.value || stagingFile.value || loadingRemote.value) return
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const payload: Record<string, unknown> = {
      revision: form.value.revision,
      enabled: form.value.enabled,
      webdav_url: form.value.webdav_url.trim(),
      webdav_username: form.value.webdav_username.trim(),
      schedule_time: form.value.schedule_time.trim(),
      keep: Number(form.value.keep) || 0,
      timeout: Number(form.value.timeout) || 60,
      clear_password: clearPassword.value,
      generate_key: generateKey,
    }
    if (passwordInput.value) payload.webdav_password = passwordInput.value
    if (keyInput.value.trim()) payload.encryption_key = keyInput.value.trim()
    const res = await apiPut<BackupForm & { generated_key?: string }>('/settings/backup', payload)
    form.value = res
    void history()
    remoteFiles.value = []
    stagedResult.value = null
    if (payload.encryption_key) generatedKey.value = ''
    passwordInput.value = ''
    keyInput.value = ''
    clearPassword.value = false
    if (res.generated_key) {
      generatedKey.value = res.generated_key
      notice.value = '已生成并保存新的备份加密密钥。请立即离线抄录，此密钥仅展示这一次。'
    } else {
      notice.value = 'WebDAV 备份配置已保存并动态生效，无需重启容器。'
    }
    emit('changed')
    await refresh()
  } catch (e) {
    configChanged.value = e instanceof Error && e.message === 'backup_settings_changed'
    error.value = fmtErr(e, '保存备份配置失败')
  } finally {
    saving.value = false
  }
}

async function testConnection() {
  testing.value = true
  error.value = ''
  notice.value = ''
  try {
    const payload: Record<string, unknown> = {
      webdav_url: form.value.webdav_url.trim(),
      webdav_username: form.value.webdav_username.trim(),
      timeout: Number(form.value.timeout) || 60,
    }
    if (passwordInput.value) payload.webdav_password = passwordInput.value
    const res = await api<{ ok: boolean; remote_count: number }>('/settings/backup/test', payload)
    notice.value = `WebDAV 连接测试成功，远端当前可识别 ${res.remote_count} 份加密备份。`
  } catch (e) {
    error.value = fmtErr(e, 'WebDAV 连接测试失败')
  } finally {
    testing.value = false
  }
}

async function run() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await api('/backups/run', {revision:form.value.revision})
    queued.value = true
    notice.value = queuedNotice
    await refresh()
  } catch (e) {
    if (e instanceof Error && e.message === 'backup_settings_changed') configChanged.value = true
    error.value = fmtErr(e, '启动备份失败')
  } finally {
    busy.value = false
  }
}

async function loadRemote() {
  loadingRemote.value = true
  error.value = ''
  try {
    const res = await api<{ files: string[] }>('/backups/remote')
    remoteFiles.value = res.files || []
  } catch (e) {
    error.value = fmtErr(e, '读取远端备份列表失败')
  } finally {
    loadingRemote.value = false
  }
}

type Drills={due:boolean;last_verified:string|null;entries:{at:string;filename:string;current:boolean;verified:boolean}[]}
const readiness=ref<InstanceType<typeof BackupReadiness>>()
const drills=ref<Drills>()
const drillError=ref(false)
const lastDrill=computed(()=>drills.value?.entries.find(e=>e.current))
const recentRun=computed(()=>status.value?.runs.find(r=>r.current_target))
let drillRequest=0
async function history(){
  void readiness.value?.refresh()
  const id=++drillRequest
  drillError.value=false
  drills.value=undefined
  try{
    const data=await api<Drills>('/backups/verification-history')
    if(id===drillRequest)drills.value=data
  }catch{if(id===drillRequest)drillError.value=true}
}
async function verifyBackup(filename:string) {
  if (stagingFile.value || saving.value) return
  stagingFile.value=filename
  notice.value=error.value=''
  try {
    const res=await api<{verified:boolean;filename:string;checked_at:string}>('/backups/verify',{filename})
    if (!res.verified || res.filename!==filename) throw Error()
    notice.value=filename+' 已通过恢复校验，临时副本已清除。校验时间 '+res.checked_at
  } catch(e) {error.value=fmtErr(e,'恢复校验未完成，请检查密钥、文件和可用空间。')}
  finally {stagingFile.value='';void history()}
}

async function stageRestore(filename: string) {
  stagingFile.value = filename
  error.value = ''
  notice.value = ''
  stagedResult.value = null
  try {
    const res = await api<{ success: boolean; filename: string; staged_path: string; note: string }>(
      '/backups/stage-restore',
      { filename }
    )
    stagedResult.value = res
    notice.value = '备份文件已下载解密并通过完整性校验，未影响当前运行中的数据库。'
  } catch (e) {
    error.value = fmtErr(e, '下载或校验备份失败')
  } finally {
    stagingFile.value = ''
  }
}

async function clearStaging() {
  error.value = ''
  notice.value = ''
  try {
    const res = await api<{ success: boolean; removed: number }>('/backups/staging/clear', {})
    stagedResult.value = null
    notice.value = res.removed > 0 ? `已清理 ${res.removed} 个暂存明文数据库文件。` : '暂存目录当前无待清理文件。'
  } catch (e) {
    error.value = fmtErr(e, '清理暂存文件失败')
  }
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    notice.value = '已复制到剪贴板。'
  } catch {
    error.value = '自动复制失败，请手动选中复制。'
  }
}

function stamp(s: number | null) {
  return siteStamp(s, status.value?.timezone)
}

function size(n: number | null) {
  if (n === null) return '—'
  return n >= 1048576 ? (n / 1048576).toFixed(2) + ' MiB' : (n / 1024).toFixed(1) + ' KiB'
}

onMounted(() => {
  void loadSettings()
  void refresh()
  timer = setInterval(() => {
    if (status.value?.configured || queued.value) void refresh()
  }, 10000)
})
onBeforeUnmount(() => {
  disposed = true
  if (timer !== undefined) clearInterval(timer)
})
</script>

<template>
  <n-alert v-if="error" type="error" closable @close="error = ''">{{ error }}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice = ''">{{ notice }}</n-alert>

  <n-alert v-if="generatedKey" type="warning" class="panel">
    <div class="key-banner">
      <strong>新生成的 WebDAV 备份加密密钥（仅展示这一次，请立即离线保存）：</strong>
      <code class="mono-box">{{ generatedKey }}</code>
      <div>
        <n-button size="tiny" @click="copyText(generatedKey)">复制密钥</n-button>
        <n-button size="tiny" style="margin-left:8px" @click="generatedKey = ''">我已妥善保存</n-button>
      </div>
    </div>
  </n-alert>

  <n-alert v-if="status?.waiting_for_lock" type="info">
    备份文件或数据库暂时被占用。手动任务已保留，将按原配置自动重试，无需重复提交。排队期间请勿重启服务。
  </n-alert>
  <n-alert v-else-if="status?.queued && notice !== queuedNotice" type="info">{{ queuedNotice }}</n-alert>
  <n-alert v-if="status?.manual_error" type="warning">手动备份意外中断，结果未知。请核对执行记录及远端文件，避免重复上传。</n-alert>
  <n-alert v-if="status?.manual_cancelled_at" type="warning">
    {{stamp(status.manual_cancelled_at)}} 因配置已变更，排队中的手动备份已取消。请核对当前目标，按需重新发起备份。
  </n-alert>
  <n-alert v-if="status?.configured && status.target_verified === false" type="warning">
    当前 WebDAV 目标待首次验证。可立即备份，或等待自动任务。连接测试仅检查访问权限。
  </n-alert>
  <n-card title="首次备份与恢复检查" class="panel">
    <BackupReadiness ref="readiness"/>
    <ol v-if="status">
      <li>{{status.configured?'已配置 WebDAV':'填写 WebDAV 地址、目录与凭据，保存后测试连接'}}。在站点外安全保存恢复所需密钥。</li>
      <li>{{status.target_verified?'当前目标已有已验证备份':'执行一次手动备份，等待当前目标验证成功'}} · 定时备份{{status.enabled?'已开启':'未开启'}}</li>
      <li>选择当前目标的远端文件执行恢复校验。校验不会替换线上数据库。</li>
    </ol>
    <p v-else>尚未取得备份配置状态。</p>
    <n-alert v-if="recentRun?.status==='failed'" type="warning">当前目标最近备份失败，请核对执行记录。</n-alert>
    <p v-if="drillError" role="alert">恢复校验历史加载失败，无法判断恢复状态。</p>
    <template v-else-if="drills">
      <strong>{{lastDrill&&!lastDrill.verified?'最近校验失败，请检查文件和密钥':!drills.last_verified?'当前配置尚未通过恢复校验':drills.due?'已满 30 天，请再次校验':'当前配置近 30 天已通过恢复校验'}}</strong>
      <p v-if="lastDrill">最近校验 {{siteStamp(lastDrill.at)}} · {{lastDrill.filename}} · {{lastDrill.verified?'通过':'失败'}}</p>
    </template>
  </n-card>
  <n-card title="WebDAV 备份配置" class="panel">
    <template #header-extra>
      <n-tag size="small" :type="status?.configured ? 'success' : 'default'">
        {{ status?.configured ? '已启用' : status?.enabled ? '配置异常' : '未启用' }}
      </n-tag>
    </template>
    <n-button v-if="configChanged" size="small" :disabled="saving" @click="loadSettings()">载入最新配置并放弃当前修改</n-button>
    <form class="form-grid" @submit.prevent="save(false)">
      <label class="toggle-row">
        <input type="checkbox" v-model="form.enabled" />
        <span>启用每日加密自动备份（保存后立即生效，无需重启容器）</span>
      </label>

      <div class="field">
        <label>WebDAV 目录地址（须为 HTTPS 专用目录）</label>
        <n-input v-model:value="form.webdav_url" placeholder="https://dav.example.com/financedesk/" />
      </div>

      <div class="two-col">
        <div class="field">
          <label>WebDAV 用户名</label>
          <n-input v-model:value="form.webdav_username" :input-props="{autocomplete:'off'}" />
        </div>
        <div class="field">
          <label>
            WebDAV 密码
            <span class="muted small">{{ form.webdav_password_set ? '（已加密保存，留空保持不变）' : '（未设置）' }}</span>
          </label>
          <n-input type="password" v-model:value="passwordInput" show-password-on="click" :input-props="{autocomplete:'new-password'}" placeholder="输入新密码以更新" />
          <label v-if="form.webdav_password_set" class="small muted">
            <input type="checkbox" v-model="clearPassword" /> 清除已保存密码
          </label>
        </div>
      </div>

      <div class="field">
        <label>
          独立备份加密密钥（AES-256-GCM，32 字节 Base64URL）
          <span class="muted small">{{ form.encryption_key_set ? '（已加密保存，留空保持不变）' : '（未设置）' }}</span>
        </label>
        <div class="inline-row">
          <n-input type="password" v-model:value="keyInput" show-password-on="click" placeholder="粘贴已有 32 字节 Base64URL 密钥，或点击右侧一键生成" />
          <n-button size="small" :loading="saving" :disabled="loadingRemote || !!stagingFile" @click="save(true)">一键生成新密钥</n-button>
        </div>
      </div>

      <p class="small muted">立即备份使用已保存的配置。再次保存会取消排队中的手动备份，进行中的备份仍按原目标完成。更换目录、账号、密码或加密密钥后，需重新验证备份。若已过今天的计划时间，调度器会尝试补做新目标的备份，逾期检查从启用或切换时刻起留出一小时。当前目标当天自动备份已成功时，仅调整计划时间不会重复执行或触发逾期告警。旧记录保留，自动清理仅处理当前配置下验证的文件。请保留解密旧文件所需的密钥。</p>
      <div class="three-col">
        <div class="field">
          <label>自动备份时间（{{ status?.timezone || 'Asia/Shanghai' }}）</label>
          <n-input v-model:value="form.schedule_time" placeholder="03:00" />
        </div>
        <div class="field">
          <label>远端保留份数（0 = 不自动删除）</label>
          <input class="num-input" type="number" min="0" max="3650" v-model.number="form.keep" />
        </div>
        <div class="field">
          <label>请求超时（秒，5–300）</label>
          <input class="num-input" type="number" min="5" max="300" v-model.number="form.timeout" />
        </div>
      </div>

      <div class="backup-actions">
        <n-button size="small" type="primary" attr-type="submit" :loading="saving" :disabled="loadingRemote || !!stagingFile">保存配置</n-button>
        <n-button size="small" :loading="testing" @click="testConnection">测试 WebDAV 连接</n-button>
        <n-button size="small" :loading="busy" :disabled="!form.revision || saving || configChanged || !status?.configured || status.running || status.queued || queued" @click="run">立即备份</n-button>
        <n-button size="small" @click="refresh">刷新状态</n-button>
      </div>
    </form>
  </n-card>

  <n-card title="备份执行记录" class="panel">
    <div v-if="status?.runs.length" class="table-scroll">
      <table>
        <thead>
          <tr><th>开始时间</th><th>方式</th><th>结果</th><th>文件 / 详情</th><th>大小</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in status.runs" :key="item.id">
            <td>{{ stamp(item.started_at) }}</td>
            <td :title="item.trigger">{{ item.trigger === 'scheduled' ? '自动' : '手动' }}</td>
            <td :title="item.status">
              <span v-if="item.current_target === false" class="small muted">旧配置 · </span>
              <n-tag size="small" :type="item.status === 'success' ? 'success' : item.status === 'failed' ? 'error' : 'default'">
                {{ names[item.status] || item.status }}
              </n-tag>
            </td>
            <td>
              <div class="backup-filename">{{ item.filename || '—' }}</div>
              <div v-if="item.error_code" class="muted small">{{ backupError(item.error_code) }} <code>{{ item.error_code }}</code></div>
              <div v-if="item.warning_code" class="muted small">保留策略警告 · {{ backupError(item.warning_code) }} <code>{{ item.warning_code }}</code></div>
              <details v-if="item.sha256"><summary>SHA-256</summary><pre>{{ item.sha256 }}</pre></details>
            </td>
            <td>{{ size(item.size_bytes) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">暂无备份记录</div>
  </n-card>

  <n-card title="远端备份与恢复校验" class="panel">
    <template #header-extra>
      <div class="backup-actions">
        <n-button size="small" :loading="loadingRemote" :disabled="saving" @click="loadRemote">读取远端列表</n-button>
        <n-button size="small" @click="clearStaging">清理暂存副本</n-button>
      </div>
    </template>
    <n-alert v-if="!status?.configured" type="warning">尚未配置远端备份。迁移或升级前请先验证可用的离线副本。</n-alert>
    <n-alert v-if="drills?.due&&status?.configured" type="warning">当前配置近 30 天未通过恢复校验。可在监控中开启定期提醒。</n-alert>
    <details v-if="drills"><summary>恢复校验记录 · 当前配置最近成功 {{siteStamp(drills.last_verified)}}</summary>
      <p v-if="!drills.entries.length">尚无记录</p>
      <p v-for="r in drills.entries" :key="r.at">{{siteStamp(r.at)}} · {{r.filename}} · {{r.verified?'通过':'失败'}} · {{r.current?'当前配置':'历史配置'}}</p>
    </details>
    <p class="muted small">建议升级前、迁移前和更换密钥后对最新文件执行「仅校验恢复」。系统下载并解密，在临时目录按恢复流程检查数据库，结束后清除本次副本。请另行保管主密钥与备份密钥。</p>
    <p class="muted small">选择「下载并校验至暂存区」将把远端密文下载并解密至安全暂存目录，完成完整性与外键验证，绝不热覆盖正在运行中的数据库。</p>
    <n-alert v-if="stagedResult" type="info" class="panel">
      <div><strong>已完成校验：</strong>{{ stagedResult.filename }}</div>
      <div><strong>暂存文件：</strong><code>{{ stagedResult.staged_path }}</code></div>
      <div class="small">{{ stagedResult.note }}</div>
    </n-alert>
    <div v-if="remoteFiles.length" class="table-scroll">
      <table>
        <thead><tr><th>远端加密备份文件</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="file in remoteFiles" :key="file">
            <td class="backup-filename">{{ file }}</td>
            <td>
              <n-button size="tiny" :disabled="saving || !!stagingFile" @click="verifyBackup(file)">仅校验恢复</n-button>
              <n-button size="tiny" :loading="stagingFile === file" :disabled="saving || !!stagingFile" @click="stageRestore(file)">下载并校验至暂存区</n-button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">点击右上角“读取远端列表”查看 WebDAV 中的已加密备份</div>
  </n-card>
</template>

<style scoped>
.form-grid { display: flex; flex-direction: column; gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field label { font-size: 13px; font-weight: 500; }
.toggle-row { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 500; }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.three-col { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.inline-row { display: flex; gap: 8px; align-items: center; }
.num-input {
  height: 34px; padding: 0 10px; border-radius: 4px;
  border: 1px solid var(--border); background: var(--bg); color: inherit;
}
.backup-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.backup-filename { font-family: monospace; font-size: 12px; overflow-wrap: anywhere; }
.key-banner { display: flex; flex-direction: column; gap: 8px; }
.mono-box { display: block; padding: 8px; border-radius: 5px; background: var(--bg); font-family: monospace; word-break: break-all; }
@media (max-width: 720px) { .two-col, .three-col { grid-template-columns: 1fr; } }
</style>
