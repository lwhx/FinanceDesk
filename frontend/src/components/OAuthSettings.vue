<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { NAlert, NButton, NCard, NInput, NTag } from 'naive-ui'
import { api, apiPut } from '../api'
import McpScopePicker from './McpScopePicker.vue'
import type { McpTool } from '../mcpScopes'
import OAuthActivity from './OAuthActivity.vue'
const revision = ref(0)

interface Registration {
  client_id: string
  configured: boolean
  active: boolean
  resource: string
  scope: string
  redirect_uri: string
}
const props = defineProps<{ enabled: boolean; tools:McpTool[] }>()
const endpoint = '/settings/mcp/oauth'
const config = ref<Registration>()
const scopes = ref<string[]>([])
const password = ref('')
const secret = ref('')
const pending = ref(false)
const error = ref('')
const notice = ref('')
const messages: Record<string, string> = {
  invalid_scope: '请选择有效权限，同步持仓需同时允许读取持仓。',
  invalid_current_password: '管理员密码不正确。',
  too_many_attempts: '验证过于频繁，请稍后重试。',
  invalid_redirect_uri: '请填写 ChatGPT 管理页面提供的完整回调地址。',
  oauth_https_required: '请先在基础设置中填写本站的 HTTPS 公网地址。',
}

async function load() {
  try {
    config.value = await api<Registration>(endpoint)
    scopes.value = config.value.scope.split(" ")
    error.value = ''
  } catch {
    error.value = '无法读取 OAuth 设置，请刷新重试。'
  }
}

async function configure(disable: boolean) {
  const cfg = config.value
  if (!cfg || pending.value || !password.value) return
  const action = disable ? '停用 OAuth' : '重置客户端密钥'
  if (cfg.configured && !window.confirm(action + '将立即撤销所有 ChatGPT 授权，继续吗？')) return
  pending.value = true
  error.value = notice.value = ''
  try {
    const result = await api<{ client_secret: string | null }>(endpoint, {
      current_password: password.value, redirect_uri: disable ? null : cfg.redirect_uri.trim(),
    })
    secret.value = result.client_secret || ''
    notice.value = disable ? 'OAuth 已停用，原有独立 Bearer Token 仍可使用。' : ''
    revision.value++
    await load()
  } catch (e) {
    error.value = (e instanceof Error && messages[e.message]) || '保存失败，请刷新核对当前状态。'
  } finally {
    password.value = ''
    pending.value = false
  }
}
async function saveScopes() {
  if (!config.value?.configured || pending.value || !password.value || !scopes.value.length) return
  pending.value = true
  error.value = notice.value = ''
  try {
    const result = await apiPut<{scope:string}>(endpoint+'/scopes', {
      scopes:scopes.value, current_password:password.value,
    })
    config.value.scope = result.scope
    scopes.value = result.scope.split(' ')
    notice.value = '默认权限已保存。请在 ChatGPT 重新授权并核对授权页，已有令牌及密钥不变。'
  } catch (e) {
    error.value = (e instanceof Error && messages[e.message]) || '保存权限失败，请刷新重试。'
  } finally {
    password.value = ''
    pending.value = false
  }
}
async function copySecret() {
  try {
    await navigator.clipboard.writeText(secret.value)
    notice.value = '已复制密钥，请妥善保管。'
  } catch {
    error.value = '无法访问剪贴板，请手动复制。'
  }
}
watch(() => props.enabled, load)
onMounted(load)
</script>

<template>
  <n-card title="ChatGPT Pro · OAuth 授权" class="panel">
    <template #header-extra>
      <n-tag size="small" :type="config?.active ? 'success' : 'default'">
        {{ config?.active ? '已启用' : config?.configured ? '暂停' : '未启用' }}
      </n-tag>
    </template>
    <div class="oauth-panel">
      <n-alert v-if="error" type="error">{{ error }}</n-alert>
      <n-alert v-if="notice" type="success">{{ notice }}</n-alert>
      <n-alert v-if="secret" type="warning" title="Client Secret 仅显示一次">
        <code>{{ secret }}</code>
        <div class="actions">
          <n-button size="small" @click="copySecret">复制密钥</n-button>
          <n-button size="small" @click="secret = ''; notice = ''">已保存，关闭</n-button>
        </div>
      </n-alert>
      <template v-if="config">
        <p>在 ChatGPT 中选择 OAuth，填写下方地址、Client ID 和生成的密钥。初始权限仅允许投递日报。访问令牌有效 1 小时，客户端每次成功刷新后可再续期 90 天。</p>
        <div>MCP 地址 <code>{{ config.resource }}</code></div>
        <div>Client ID <code>{{ config.client_id }}</code> · 新连接默认权限 <code>{{ config.scope }}</code></div>
        <n-alert v-if="!config.resource.startsWith('https://')" type="warning">请先在基础设置中保存 HTTPS 公网地址。</n-alert>
        <n-alert v-else-if="!enabled" type="warning">请先启用上方 MCP 服务。</n-alert>
        <n-alert v-else-if="config.configured && !config.active" type="warning">访问地址已变更，请重置密钥并重新连接。</n-alert>
        <label>ChatGPT 回调地址（须与客户端显示的地址完全一致）
          <n-input v-model:value="config.redirect_uri" :disabled="pending" />
        </label>
        <div v-if="config.configured">
          <strong>新连接默认权限</strong>
          <p class="muted small">保存后在 ChatGPT 重新授权。客户端明确指定范围时，以授权页列出的权限为准。自动续期不会扩大已授权范围，移除原授权请在下方单独撤销。</p>
          <McpScopePicker v-model="scopes" />
        </div>
        <n-input v-model:value="password" type="password" :input-props="{autocomplete:'current-password'}" placeholder="FinanceDesk 管理员当前密码" />
        <div class="actions">
          <n-button v-if="config.configured" type="primary" size="small" :loading="pending"
            :disabled="!password || !scopes.length" @click="saveScopes">保存默认权限</n-button>
          <n-button :type="config.configured?'default':'primary'" size="small" :loading="pending"
            :disabled="!password || !enabled || !config.resource.startsWith('https://') || !config.redirect_uri.trim()"
            @click="configure(false)">{{ config.configured ? '保存并重置密钥' : '启用并生成密钥' }}</n-button>
          <n-button v-if="config.configured" type="error" size="small" :disabled="pending || !password"
            @click="configure(true)">停用并撤销全部 OAuth 授权</n-button>
        </div>
      </template>
    </div>
  </n-card>
  <OAuthActivity :target="scopes" :saved="config?.scope.split(' ')" :key="revision" :tools="tools" :active="config?.active"/>
</template>

<style scoped>
.oauth-panel { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
p { margin: 0; }
code { overflow-wrap: anywhere; user-select: all; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px; }
</style>
