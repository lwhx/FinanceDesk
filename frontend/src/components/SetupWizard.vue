<script setup lang="ts">
import { computed, ref } from 'vue'
import { NCard, NInput, NButton, NAlert } from 'naive-ui'
import { api } from '../api'

const props = defineProps<{
  requireSetupToken: boolean
  detectedOrigin: string
  initialSiteName: string
}>()
const emit = defineEmits<{
  (e: 'completed', payload: { username: string; site_name: string }): void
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

const username = ref('admin')
const password = ref('')
const confirmPassword = ref('')
const timezone = ref('Asia/Shanghai')
const siteName = ref(props.initialSiteName || 'FinanceDesk')
const webOrigin = ref(window.location.origin || props.detectedOrigin)
const setupToken = ref('')
const busy = ref(false)
const error = ref('')

const isPlainHttpWarning = computed(() => {
  try {
    const u = new URL(webOrigin.value.trim())
    return u.protocol === 'http:' && !['localhost', '127.0.0.1'].includes(u.hostname)
  } catch {
    return false
  }
})

const errorLabels: Record<string, string> = {
  invalid_username: '管理员账号仅支持 2–64 位字母、数字及 ._- 字符',
  weak_password: '管理员密码长度至少需要 10 个字符',
  invalid_timezone: '请选择有效的系统时区',
  invalid_web_origin: '访问地址格式无效，须为协议 + 域名/IP（可选端口），不得包含路径',
  invalid_setup_token: '初始化令牌不正确',
  setup_closed: '系统已完成初始化，请刷新页面后登录',
  too_many_attempts: '尝试次数过多，请稍后再试',
}

async function submit() {
  error.value = ''
  if (password.value.length < 10) {
    error.value = '管理员密码长度至少需要 10 个字符'
    return
  }
  if (password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  if (props.requireSetupToken && !setupToken.value.trim()) {
    error.value = '请填写服务器一次性初始化授权码（通过 CLI setup-code 获取）'
    return
  }
  busy.value = true
  try {
    const res = await api<{ username: string; site_name: string }>('/setup', {
      username: username.value.trim(),
      password: password.value,
      timezone: timezone.value,
      web_origin: webOrigin.value.trim(),
      site_name: siteName.value.trim() || 'FinanceDesk',
      setup_token: props.requireSetupToken ? setupToken.value.trim() : undefined,
    })
    password.value = ''
    confirmPassword.value = ''
    setupToken.value = ''
    emit('completed', res)
  } catch (e) {
    const msg = e instanceof Error ? e.message : '初始化失败'
    error.value = errorLabels[msg] || msg
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-shell">
    <n-card class="login-card setup-card">
      <div class="brand-mark">FD</div>
      <h1>FinanceDesk 初始化设置</h1>
      <p class="muted">欢迎使用 FinanceDesk，请创建管理员账号并确认基础参数。完成后安装入口将自动永久关闭。</p>
      <form @submit.prevent="submit">
        <label>管理员账号</label>
        <n-input v-model:value="username" :input-props="{autocomplete:'username'}" placeholder="admin" />

        <label>管理员密码（至少 10 位）</label>
        <n-input type="password" v-model:value="password" show-password-on="click" :input-props="{autocomplete:'new-password'}" />

        <label>确认密码</label>
        <n-input type="password" v-model:value="confirmPassword" show-password-on="click" :input-props="{autocomplete:'new-password'}" />

        <label>系统名称</label>
        <n-input v-model:value="siteName" placeholder="FinanceDesk" />

        <label>系统时区</label>
        <select v-model="timezone" class="native-select">
          <option v-for="tz in TIMEZONES" :key="tz" :value="tz">{{ tz }}</option>
        </select>

        <label>访问地址（Origin）</label>
        <n-input v-model:value="webOrigin" placeholder="http://192.168.1.10:18765 或 https://desk.example.com" />
        <p class="muted small">用于防跨站请求保护与生成日报链接，请与浏览器地址栏保持一致。</p>
        <n-alert v-if="isPlainHttpWarning" type="warning" :show-icon="false">
          当前为非本机明文 HTTP 访问：登录凭据与会话 Cookie 将不启用 Secure 标志并明文传输，仅建议在可信局域网或内网隧道使用；公网部署请配置 HTTPS 反向代理。
        </n-alert>

        <template v-if="requireSetupToken">
          <label>服务器初始化授权码（防抢注）</label>
          <n-input type="password" v-model:value="setupToken" show-password-on="click" placeholder="输入一次性初始化授权码" />
          <p class="muted small">在服务器执行 <code>docker compose exec app python -m backend.cli setup-code</code> 获取（或使用部署时设置的 <code>FINANCEDESK_SETUP_TOKEN</code>），初始化完成后自动失效。</p>
        </template>

        <n-alert v-if="error" type="error" :show-icon="false">{{ error }}</n-alert>
        <n-button type="primary" attr-type="submit" block :loading="busy">完成初始化</n-button>
      </form>
      <p class="muted small">A 股交易日历与开盘验证基准固定为 Asia/Shanghai，不受界面展示时区影响。</p>
    </n-card>
  </div>
</template>

<style scoped>
.setup-card { max-width: 460px; }
.native-select {
  width: 100%;
  height: 34px;
  padding: 0 10px;
  border-radius: 4px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: inherit;
  margin-bottom: 10px;
}
</style>
