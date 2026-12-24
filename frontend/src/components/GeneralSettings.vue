<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { NCard, NInput, NButton, NAlert, NTag } from 'naive-ui'
import { api, apiPut } from '../api'

const emit = defineEmits<{
  (e: 'site-updated', payload: { site_name: string; timezone: string }): void
  (e: 'relogin', message: string): void
}>()

const TIMEZONES = [
  'Asia/Shanghai',
  'Asia/Hong_Kong',
  'Asia/Singapore',
  'Asia/Tokyo',
  'UTC',
  'America/New_York',
  'Europe/London',
]

const siteName = ref('FinanceDesk')
const timezone = ref('Asia/Shanghai')
const webOrigin = ref('')
const originalOrigin = ref('')
const adminUsername = ref('admin')
const legacyEnvKeys = ref<string[]>([])

const newUsername = ref('')
const usernameCurrentPw = ref('')
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')

const loading = ref(false)
const savingGeneral = ref(false)
const savingUser = ref(false)
const savingPw = ref(false)
const error = ref('')
const notice = ref('')

const isPlainHttpWarning = computed(() => {
  try {
    const u = new URL(webOrigin.value.trim())
    return u.protocol === 'http:' && !['localhost', '127.0.0.1'].includes(u.hostname)
  } catch {
    return false
  }
})

const errorLabels: Record<string, string> = {
  invalid_site_name: '系统名称不能为空且不超过 64 个字符',
  invalid_timezone: '无效的 IANA 时区',
  invalid_web_origin: '访问地址格式错误，应为 http(s)://host[:port]，不含路径',
  invalid_username: '用户名仅支持 2–64 位字母、数字及 ._- 字符',
  weak_password: '新密码至少需要 10 个字符',
  invalid_credentials: '当前密码不正确',
  too_many_attempts: '尝试次数过多，请稍后再试',
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await api<{
      site_name: string
      timezone: string
      web_origin: string
      admin_username: string
      legacy_env_keys: string[]
    }>('/settings/general')
    siteName.value = data.site_name
    timezone.value = data.timezone
    webOrigin.value = data.web_origin
    originalOrigin.value = data.web_origin
    adminUsername.value = data.admin_username || 'admin'
    newUsername.value = adminUsername.value
    legacyEnvKeys.value = data.legacy_env_keys || []
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载基础设置失败'
  } finally {
    loading.value = false
  }
}

async function saveGeneral() {
  error.value = ''
  notice.value = ''
  const targetOrigin = webOrigin.value.trim().replace(/\/+$/, '')
  if (targetOrigin !== originalOrigin.value && targetOrigin !== window.location.origin) {
    const ok = window.confirm(
      `即将把访问地址修改为 ${targetOrigin}（与当前浏览器地址 ${window.location.origin} 不同）。保存后需通过新地址访问并重新登录，确认继续？`
    )
    if (!ok) return
  }
  savingGeneral.value = true
  try {
    const data = await apiPut<{ site_name: string; timezone: string; web_origin: string }>('/settings/general', {
      site_name: siteName.value.trim(),
      timezone: timezone.value,
      web_origin: targetOrigin,
    })
    originalOrigin.value = data.web_origin
    notice.value = '基础设置已保存并动态生效。'
    emit('site-updated', { site_name: data.site_name, timezone: data.timezone })
  } catch (e) {
    const msg = e instanceof Error ? e.message : '保存失败'
    error.value = errorLabels[msg] || msg
  } finally {
    savingGeneral.value = false
  }
}

async function changeUsername() {
  error.value = ''
  notice.value = ''
  if (!usernameCurrentPw.value) {
    error.value = '请输入当前密码以确认修改管理员账号'
    return
  }
  savingUser.value = true
  try {
    await api('/settings/admin/username', {
      current_password: usernameCurrentPw.value,
      new_username: newUsername.value.trim(),
    })
    usernameCurrentPw.value = ''
    emit('relogin', '管理员账号已修改，所有会话已失效，请使用新账号重新登录。')
  } catch (e) {
    const msg = e instanceof Error ? e.message : '修改失败'
    error.value = errorLabels[msg] || msg
  } finally {
    savingUser.value = false
  }
}

async function changePassword() {
  error.value = ''
  notice.value = ''
  if (newPassword.value.length < 10) {
    error.value = '新密码至少需要 10 个字符'
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    error.value = '两次输入的新密码不一致'
    return
  }
  savingPw.value = true
  try {
    await api('/settings/admin/password', {
      current_password: oldPassword.value,
      new_password: newPassword.value,
    })
    oldPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
    emit('relogin', '管理员密码已修改，所有会话已失效，请重新登录。')
  } catch (e) {
    const msg = e instanceof Error ? e.message : '修改失败'
    error.value = errorLabels[msg] || msg
  } finally {
    savingPw.value = false
  }
}

onMounted(() => void load())
</script>

<template>
  <n-alert v-if="error" type="error" closable @close="error = ''">{{ error }}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice = ''">{{ notice }}</n-alert>

  <n-alert v-if="legacyEnvKeys.length" type="info" class="panel">
    检测到旧版环境变量（{{ legacyEnvKeys.join(', ') }}）。当前所有业务配置均以 SQLite 数据库为准，可安全从 Docker Compose / .env 中移除这些旧变量。
  </n-alert>

  <n-card title="基础设置" class="panel">
    <form class="settings-form" @submit.prevent="saveGeneral">
      <div class="field">
        <label>系统名称</label>
        <n-input v-model:value="siteName" :disabled="loading" />
      </div>
      <div class="field">
        <label>系统时区</label>
        <select v-model="timezone" class="native-select" :disabled="loading">
          <option v-for="tz in TIMEZONES" :key="tz" :value="tz">{{ tz }}</option>
        </select>
        <small class="muted">作用于界面时间展示、自动备份调度与监控截止时间；A 股交易日历与 09:15 集合竞价验证保持北京时间。</small>
      </div>
      <div class="field">
        <label>访问地址（Origin）</label>
        <n-input v-model:value="webOrigin" :disabled="loading" placeholder="http://192.168.1.10:18765 或 https://desk.example.com" />
        <small class="muted">修改立即生效。若误配导致无法登录，可在宿主机执行 <code>python -m backend.cli reset-origin --origin ...</code> 恢复。</small>
        <n-alert v-if="isPlainHttpWarning" type="warning" :show-icon="false">
          当前为非本机明文 HTTP 地址：会话 Cookie 不启用 Secure 标志，仅建议在局域网或内网隧道环境使用；公网环境请配置 HTTPS 反向代理。
        </n-alert>
      </div>
      <div>
        <n-button type="primary" attr-type="submit" size="small" :loading="savingGeneral">保存基础设置</n-button>
      </div>
    </form>
  </n-card>

  <n-card title="管理员账号与密码" class="panel">
    <template #header-extra><n-tag size="small">当前账号：{{ adminUsername }}</n-tag></template>
    <div class="admin-grid">
      <form class="settings-form" @submit.prevent="changeUsername">
        <h4>修改管理员账号</h4>
        <div class="field">
          <label>新管理员账号</label>
          <n-input v-model:value="newUsername" :input-props="{autocomplete:'username'}" />
        </div>
        <div class="field">
          <label>当前密码确认</label>
          <n-input type="password" v-model:value="usernameCurrentPw" show-password-on="click" :input-props="{autocomplete:'current-password'}" />
        </div>
        <div>
          <n-button attr-type="submit" size="small" :loading="savingUser">更新账号</n-button>
        </div>
      </form>

      <form class="settings-form" @submit.prevent="changePassword">
        <h4>修改管理员密码</h4>
        <div class="field">
          <label>当前密码</label>
          <n-input type="password" v-model:value="oldPassword" show-password-on="click" :input-props="{autocomplete:'current-password'}" />
        </div>
        <div class="field">
          <label>新密码（至少 10 位）</label>
          <n-input type="password" v-model:value="newPassword" show-password-on="click" :input-props="{autocomplete:'new-password'}" />
        </div>
        <div class="field">
          <label>确认新密码</label>
          <n-input type="password" v-model:value="confirmPassword" show-password-on="click" :input-props="{autocomplete:'new-password'}" />
        </div>
        <div>
          <n-button type="primary" attr-type="submit" size="small" :loading="savingPw">更新密码</n-button>
        </div>
      </form>
    </div>
    <p class="muted small">修改账号或密码后将自动吊销所有已登录会话，需重新登录。</p>
  </n-card>
</template>

<style scoped>
.settings-form { display: flex; flex-direction: column; gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field label { font-size: 13px; font-weight: 500; }
.native-select {
  height: 34px; padding: 0 10px; border-radius: 4px;
  border: 1px solid var(--border); background: var(--bg); color: inherit;
}
.admin-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; margin-bottom: 10px; }
h4 { margin: 0 0 4px; font-size: 14px; }
@media (max-width: 720px) { .admin-grid { grid-template-columns: 1fr; } }
</style>
