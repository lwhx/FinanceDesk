<script setup lang="ts">
import { stamp } from '../time'
import TokenEditor from './TokenEditor.vue'
import { expiryHint, scopeLabel, type McpTool } from '../mcpScopes'
import { fieldValue } from '../sections'
import McpCatalog from './McpCatalog.vue'
import McpScopePicker from './McpScopePicker.vue'
import OAuthSettings from './OAuthSettings.vue'
import {deadline} from '../accessCheck'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { NCard, NInput, NButton, NAlert, NTag } from 'naive-ui'
import { api, apiPut } from '../api'

const props = defineProps<{timezone:string}>()

interface McpConfig {
  enabled: boolean
  public_url: string
}
interface TokenMeta {
  revision:string
  scopes: string[]
  id: number
  legacy_id?: string | null
  name: string
  kind?: string
  token_prefix: string
  status: string
  expired?: boolean
  created_at: string
  expires_at?: string | null
  last_used_at: string | null
  revoked_at: string | null
}
interface PublishLog {
  is_test: number
  id: number
  saved_at: string
  trade_date: string
  status: string
  version: number | null
  error_code: string | null
  source: string
  token_name?: string | null
}

const config = ref<McpConfig>({ enabled: true, public_url: '' })
const tokens = ref<TokenMeta[]>([])
const selected=ref<TokenMeta>()
const more=ref(false),loadingMore=ref(false)
let generation=0
async function older(){
  if(loadingMore.value)return
  const id=generation
  loadingMore.value=true
  try{
    const page=await api<TokenMeta[]>('/settings/mcp/tokens?offset='+tokens.value.length)
    if(id!==generation)return
    const ids=new Set(tokens.value.map(t=>t.id))
    tokens.value.push(...page.filter(t=>!ids.has(t.id)))
    more.value=page.length===100
  }catch{error.value='无法读取更早的令牌，请刷新。'}
  finally{loadingMore.value=false}
}
const tools = ref<McpTool[]>([])
const logs = ref<PublishLog[]>([])
const scopes = ref(['reports.write'])
const newTokenName = ref('')
const expiresInDays = ref<string>('90')
const currentPassword = ref('')
const createdPlainToken = ref('')

const saving = ref(false)
const creating = ref(false)
const testing = ref(false)
const revokingId = ref<number | null>(null)
const error = ref('')
const notice = ref('')
const errorLabels: Record<string, string> = {
  stale_token:'令牌已被修改，请关闭编辑并刷新后重试。',
  token_not_editable:'该令牌无法编辑，已吊销的令牌不能恢复。',
  invalid_public_url: '访问地址必须为合法的 http:// 或 https:// URL',
  invalid_scope: '请选择有效权限，同步持仓需同时允许读取持仓',
  invalid_token_name: '令牌名称不能为空且不超过 100 个字符',
  invalid_token_expiry: '请选择未来 3650 天以内的到期时间，或选择永不过期。恢复已过期令牌需更新有效期。',
  invalid_current_password: '管理员当前密码不正确',
  too_many_attempts: '验证失败次数过多，请稍后再试',
  token_not_found: '目标令牌不存在',
  mcp_token_limit_reached: '有效 MCP 令牌数量已达上限（50 个），请先吊销不再使用的令牌',
  mcp_unreachable: 'MCP 网关状态异常，请检查服务日志',
}
function fmtErr(e: unknown, fallback: string) {
  const raw = e instanceof Error ? e.message : fallback
  return errorLabels[raw] || raw
}

async function load() {
  const id=++generation
  selected.value=undefined
  error.value = ''
  try {
    const [cfg, toks, allLogs] = await Promise.all([
      api<McpConfig>('/settings/mcp'),
      api<TokenMeta[]>('/settings/mcp/tokens'),
      api<PublishLog[]>('/publish-logs?limit=50'),
    ])
    if(id!==generation)return
    more.value=toks.length===100
    config.value = cfg
    tokens.value = toks
    logs.value = allLogs.filter(x => x.source === 'mcp')
  } catch (e) {
    error.value = fmtErr(e, '加载 MCP 配置失败')
  }
}

async function saveConfig() {
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    config.value = await apiPut<McpConfig>('/settings/mcp', {
      enabled: config.value.enabled,
      public_url: config.value.public_url.trim(),
    })
    notice.value = 'MCP 服务配置已保存并立即生效。'
  } catch (e) {
    error.value = fmtErr(e, '保存失败')
  } finally {
    saving.value = false
  }
}

async function createNewToken() {
  if (!newTokenName.value.trim()) {
    error.value = '请输入令牌名称（例如：Dot 每日复盘）'
    return
  }
  if (!currentPassword.value) {
    error.value = '创建令牌需输入管理员当前密码进行二次验证'
    return
  }
  const rawDays = expiresInDays.value.trim()
  let parsedDays: number | null = null
  if (rawDays !== '') {
    const n = Number(rawDays)
    if (!Number.isInteger(n) || n < 1 || n > 3650) {
      error.value = '有效期须为 1–3650 之间的整数天数，或留空表示永不过期'
      return
    }
    parsedDays = n
  }
  creating.value = true
  error.value = ''
  notice.value = ''
  try {
    const res = await api<{ token: string; meta: TokenMeta }>('/settings/mcp/tokens', {
      name: newTokenName.value.trim(),
      expires_in_days: parsedDays,
      scopes: scopes.value,
      current_password: currentPassword.value,
    })
    createdPlainToken.value = res.token
    newTokenName.value = ''
    scopes.value = ['reports.write']
    currentPassword.value = ''
    tokens.value = [res.meta, ...tokens.value]
    notice.value = '已创建新 MCP Token。明文仅展示这一次，请立即复制保存。'
  } catch (e) {
    error.value = fmtErr(e, '创建令牌失败')
  } finally {
    creating.value = false
  }
}

async function revoke(id: number, name: string) {
  if (!window.confirm(`确定立即吊销令牌「${name}」？吊销后使用该令牌的请求将立即返回 401。`)) return
  revokingId.value = id
  error.value = ''
  notice.value = ''
  try {
    await api('/settings/mcp/tokens/' + id + '/revoke', {})
    notice.value = `令牌「${name}」已吊销并立即生效。`
    await load()
  } catch (e) {
    error.value = fmtErr(e, '吊销失败')
  } finally {
    revokingId.value = null
  }
}

async function testConnection() {
  testing.value = true
  error.value = ''
  notice.value = ''
  try {
    const res = await api<{ ok: boolean; note: string }>('/settings/mcp/test', {})
    notice.value = res.note || 'MCP 网关状态正常。'
  } catch (e) {
    error.value = fmtErr(e, 'MCP 网关状态检测失败')
  } finally {
    testing.value = false
  }
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    notice.value = '已复制到剪贴板。'
  } catch {
    error.value = '复制失败，请手动选择复制。'
  }
}

function fmtTime(iso: string | null) {
  return stamp(iso, props.timezone)
}

const clock=ref(Date.now())
let tick:number
const expired=(t:TokenMeta)=>t.expired||!!(t.expires_at&&Date.parse(t.expires_at)<=clock.value)
onMounted(()=>{void load();tick=window.setInterval(()=>{clock.value=Date.now()},60000)})
onBeforeUnmount(()=>clearInterval(tick))
</script>

<template>
  <n-alert v-if="error" type="error" closable @close="error = ''">{{ error }}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice = ''">{{ notice }}</n-alert>

  <n-alert v-if="createdPlainToken" type="warning" class="panel">
    <div class="token-banner">
      <strong>新创建的 MCP Bearer Token（仅展示这一次，请立即复制配置到客户端）：</strong>
      <code class="mono-box">{{ createdPlainToken }}</code>
      <div>
        <n-button size="tiny" @click="copyText(createdPlainToken)">复制 Token</n-button>
        <n-button size="tiny" style="margin-left:8px" @click="createdPlainToken = ''">已复制，关闭提示</n-button>
      </div>
    </div>
  </n-alert>

  <n-card title="MCP 服务设置" class="panel">
    <template #header-extra>
      <n-tag size="small" :type="config.enabled ? 'success' : 'default'">{{ config.enabled ? '已启用' : '已停用' }}</n-tag>
    </template>
    <form class="form-grid" @submit.prevent="saveConfig">
      <label class="toggle-row">
        <input type="checkbox" v-model="config.enabled" />
        <span>启用 MCP 服务（停用后所有外部 MCP 调用将立即返回 503，无需重启容器）</span>
      </label>
      <div class="field">
        <label>外部访问地址（便于复制给 Dot 等客户端）</label>
        <div class="inline-row">
          <n-input v-model:value="config.public_url" placeholder="https://desk.example.com/mcp" />
          <n-button size="small" :disabled="!config.public_url" @click="copyText(config.public_url)">复制地址</n-button>
        </div>
        <small class="muted">MCP 网关与 Web 共用同一域名与端口（路径 <code>/mcp</code>），支持独立 Bearer Token 和 OAuth 访问令牌，不读取登录 Cookie，按每个连接的权限开放工具。默认仅允许 <code>publish_daily_report</code>。通过 <code>report_type</code> 指定盘前 <code>pre_market</code>、盘中 <code>intraday</code> 或盘后 <code>post_market</code>。省略时沿用盘后归档。</small>
      </div>
      <div class="actions">
        <n-button type="primary" size="small" attr-type="submit" :loading="saving">保存 MCP 设置</n-button>
        <n-button size="small" :loading="testing" @click="testConnection">检测 MCP 网关状态</n-button>
        <n-button size="small" @click="load">刷新</n-button>
      </div>
    </form>
  </n-card>

  <McpCatalog :tokens="tokens.map(t=>({...t,expired:expired(t)}))" @catalog="tools=$event"/>
  <OAuthSettings :enabled="config.enabled" :tools="tools" />

  <n-card title="MCP 访问令牌（Bearer Token）" class="panel">
    <p class="muted">令牌时间按 {{ timezone }} 显示。在下方选择「管理」可直接调整权限、有效期或暂停令牌，原密钥保持不变。已过期可重新设置有效期，吊销不可恢复。监控规则可开启到期提醒。</p>
    <McpScopePicker v-model="scopes" />
    <form class="create-grid" @submit.prevent="createNewToken">
      <n-input v-model:value="newTokenName" size="small" placeholder="令牌名称，如：Dot 每日自动投递" />
      <n-input v-model:value="expiresInDays" size="small" placeholder="有效天数（默认 90，留空永不过期）" />
      <n-input type="password" v-model:value="currentPassword" size="small" show-password-on="click" :input-props="{autocomplete:'current-password'}" placeholder="管理员当前密码（二次确认）" />
      <n-button type="primary" size="small" attr-type="submit" :loading="creating" :disabled="!scopes.length">创建新令牌</n-button>
    </form>
    <TokenEditor v-if="selected" :key="selected.id" :token="selected" :timezone="timezone" :errors="errorLabels"
      @close="selected=undefined" @saved="notice='已保存，原令牌从下次请求起使用新设置。';load()"/>
    <div v-if="tokens.length" class="table-scroll">
      <table>
        <thead>
          <tr><th>名称</th><th>权限</th><th>前缀</th><th>状态</th><th>创建时间</th><th>到期时间</th><th>最近使用</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="t in tokens" :key="t.id">
            <td>{{ t.name }}</td><td><div v-for="s in t.scopes" :key="s">{{scopeLabel(s)}} <code class="muted small">{{s}}</code></div></td>
            <td><code>{{ t.token_prefix }}...</code></td>
            <td>
              <n-tag size="small" :type="t.status === 'active' && !expired(t) ? 'success' : expired(t) ? 'warning' : 'default'">
                {{ t.status === 'paused' ? '已暂停' : t.status === 'revoked' ? '已吊销' : expired(t) ? '已过期' : '有效' }}
              </n-tag>
            </td>
            <td>{{ fmtTime(t.created_at) }}</td>
            <td>{{ t.expires_at ? fmtTime(t.expires_at) : '永不过期' }}<div v-if="t.expires_at&&t.status!=='revoked'">{{expiryHint(t.expires_at,clock)}}<div v-if="deadline((Date.parse(t.expires_at)-clock)/1000)"><strong>{{deadline((Date.parse(t.expires_at)-clock)/1000)}}</strong> · 可在管理中续期，密钥不变{{t.status==='paused'?'，请另行检查暂停状态':''}}</div></div></td>
            <td>{{ fmtTime(t.last_used_at) }}</td>
            <td>
              <n-button size="tiny" @click="selected=t">{{t.status==='revoked'?'记录':'管理'}}</n-button>
              <n-button v-if="t.status !== 'revoked'" size="tiny" type="error" :loading="revokingId === t.id" @click="revoke(t.id, t.name)">吊销</n-button>
              <span v-else class="muted small">{{ fmtTime(t.revoked_at) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">尚未创建 MCP 令牌</div>
    <n-button v-if="more" :loading="loadingMore" size="small" @click="older">加载更早的令牌</n-button>
  </n-card>

  <n-card title="最近 MCP 投递日志" class="panel">
    <div v-if="logs.length" class="table-scroll">
      <table>
        <thead><tr><th>时间（{{ timezone }}）</th><th>分区</th><th>交易日</th><th>结果</th><th>版本</th><th>令牌</th><th>错误详情</th></tr></thead>
        <tbody>
          <tr v-for="r in logs" :key="r.id">
            <td>{{ fmtTime(r.saved_at) }}</td>
            <td>{{ r.is_test?'测试':'正式' }}</td><td>{{ r.trade_date }}</td>
            <td :title="r.status"><n-tag size="small" :type="['created', 'updated', 'duplicate'].includes(r.status) ? 'success' : 'error'">{{ fieldValue('status', r.status) ?? r.status }}</n-tag></td>
            <td>{{ r.version ? 'V' + r.version : '—' }}</td>
            <td>{{ r.token_name || '—' }}</td>
            <td v-if="r.error_code">{{ fieldValue('error_code', r.error_code) }} <code class="muted small">{{ r.error_code }}</code></td>
            <td v-else>—</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">暂无 MCP 投递记录</div>
  </n-card>
</template>

<style scoped>
.form-grid { display: flex; flex-direction: column; gap: 12px; }
.toggle-row { display: flex; align-items: center; gap: 8px; font-weight: 500; font-size: 13px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field label { font-size: 13px; font-weight: 500; }
.inline-row { display: flex; gap: 8px; align-items: center; }
.create-grid { display: grid; grid-template-columns: 1.2fr 0.9fr 1fr auto; gap: 8px; margin-bottom: 12px; align-items: center; }
@media (max-width: 820px) { .create-grid { grid-template-columns: 1fr; } }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
.token-banner { display: flex; flex-direction: column; gap: 8px; }
.mono-box { display: block; padding: 8px; border-radius: 5px; background: var(--bg); font-family: monospace; word-break: break-all; }
</style>
