<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { NCard, NInput, NButton, NAlert, NTag } from 'naive-ui'
import { api, apiPut } from '../api'
import { type MonitorStatus, channelLabels, stateLabels, errorLabel, stamp } from '../monitor'

const EVENT_LABELS: Record<string, string> = {
  pre_market_missing: '盘前简报缺失',
  intraday_missing: '开盘分析缺失',
  report_missing: '盘后复盘缺失',
  calendar_missing: '交易日历缺失',
  mcp_publish: 'MCP 各时段投递失败',
  oauth_refresh: 'OAuth 连续刷新失败',
  oauth_expiring: 'OAuth 刷新期限不足 7 天',
  oauth_expired: 'OAuth 授权已过期',
  disk_space: '磁盘空间不足',
  backup_failed: 'WebDAV 备份失败',
  backup_overdue: 'WebDAV 备份超期未完成',
  backup_retention: 'WebDAV 保留策略异常',
}

interface NotifyForm {
  enabled: boolean
  serverchan_configured: boolean
  telegram_bot_token_set: boolean
  telegram_chat_id_set: boolean
  telegram_configured: boolean
  daily_limit: number
  events: string[]
}

const form = ref<NotifyForm>({
  enabled: false,
  serverchan_configured: false,
  telegram_bot_token_set: false,
  telegram_chat_id_set: false,
  telegram_configured: false,
  daily_limit: 5,
  events: Object.keys(EVENT_LABELS),
})

const sendkey = ref('')
const clearServerchan = ref(false)
const tgToken = ref('')
const tgChatId = ref('')
const clearTelegram = ref(false)

const monitorData = ref<MonitorStatus | null>(null)
const saving = ref(false)
const testing = ref('')
const error = ref('')
const notice = ref('')

const errorLabels: Record<string, string> = {
  invalid_serverchan_sendkey: 'Server酱 SendKey 格式不正确（须为 SCT... 或 sctp...t...）',
  invalid_telegram_bot_token: 'Telegram Bot Token 格式不正确',
  invalid_telegram_chat_id: 'Telegram Chat ID 必须为数字 ID（群组可带负号）',
  incomplete_telegram_config: 'Telegram Bot Token 与 Chat ID 必须同时配置',
  invalid_notify_daily_limit: '每日上限必须在 1–100 之间',
}

function fmtErr(e: unknown, fallback: string) {
  const msg = e instanceof Error ? e.message : fallback
  return errorLabels[msg] || errorLabel(msg)
}

async function load() {
  error.value = ''
  try {
    const [cfg, mon] = await Promise.all([
      api<NotifyForm>('/settings/notifications'),
      api<MonitorStatus>('/monitor'),
    ])
    form.value = cfg
    monitorData.value = mon
  } catch (e) {
    error.value = fmtErr(e, '加载消息通知配置失败')
  }
}

function toggleEvent(key: string, checked: boolean) {
  const next = new Set(form.value.events)
  if (checked) next.add(key)
  else next.delete(key)
  form.value.events = Array.from(next)
}

async function save() {
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const payload: Record<string, unknown> = {
      enabled: form.value.enabled,
      daily_limit: Number(form.value.daily_limit) || 5,
      events: form.value.events,
      clear_serverchan: clearServerchan.value,
      clear_telegram: clearTelegram.value,
    }
    if (sendkey.value.trim()) payload.serverchan_sendkey = sendkey.value.trim()
    if (tgToken.value.trim()) payload.telegram_bot_token = tgToken.value.trim()
    if (tgChatId.value.trim()) payload.telegram_chat_id = tgChatId.value.trim()
    form.value = await apiPut<NotifyForm>('/settings/notifications', payload)
    sendkey.value = ''
    tgToken.value = ''
    tgChatId.value = ''
    clearServerchan.value = false
    clearTelegram.value = false
    notice.value = '消息通知配置已保存并即时生效。'
    monitorData.value = await api<MonitorStatus>('/monitor')
  } catch (e) {
    error.value = fmtErr(e, '保存通知配置失败')
  } finally {
    saving.value = false
  }
}

async function sendTest(channel: string) {
  testing.value = channel
  error.value = ''
  notice.value = ''
  try {
    await api('/monitor/test/' + encodeURIComponent(channel), {})
    notice.value = '测试消息已入队，请稍后刷新下方投递记录。'
    monitorData.value = await api<MonitorStatus>('/monitor')
  } catch (e) {
    error.value = fmtErr(e, '测试消息发送失败')
  } finally {
    testing.value = ''
  }
}

onMounted(() => void load())
</script>

<template>
  <n-alert v-if="error" type="error" closable @close="error = ''">{{ error }}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice = ''">{{ notice }}</n-alert>

  <n-card title="消息通知配置" class="panel">
    <template #header-extra>
      <n-tag size="small" :type="form.enabled ? 'success' : 'default'">{{ form.enabled ? '已启用' : '已停用' }}</n-tag>
    </template>
    <form class="form-grid" @submit.prevent="save">
      <label class="toggle-row">
        <input type="checkbox" v-model="form.enabled" />
        <span>启用外发告警通知（仅在检测到新异常时合并推送，不推送正常状态）</span>
      </label>

      <div class="two-col">
        <div class="channel-box">
          <div class="row-head">
            <strong>Server酱</strong>
            <n-tag size="small" :type="form.serverchan_configured ? 'success' : 'default'">
              {{ form.serverchan_configured ? '已配置' : '未配置' }}
            </n-tag>
          </div>
          <div class="field">
            <label>SendKey <span class="muted small">{{ form.serverchan_configured ? '（已加密保存，留空不变）' : '' }}</span></label>
            <n-input type="password" v-model:value="sendkey" show-password-on="click" placeholder="SCT... 或 sctp...t..." />
            <label v-if="form.serverchan_configured" class="small muted">
              <input type="checkbox" v-model="clearServerchan" /> 清除 Server酱凭据
            </label>
          </div>
          <div>
            <n-button size="tiny" :loading="testing === 'serverchan'" :disabled="!form.enabled || !form.serverchan_configured" @click="sendTest('serverchan')">发送测试消息</n-button>
          </div>
        </div>

        <div class="channel-box">
          <div class="row-head">
            <strong>Telegram Bot</strong>
            <n-tag size="small" :type="form.telegram_configured ? 'success' : 'default'">
              {{ form.telegram_configured ? '已配置' : '未配置' }}
            </n-tag>
          </div>
          <div class="field">
            <label>Bot Token <span class="muted small">{{ form.telegram_bot_token_set ? '（已加密保存，留空不变）' : '' }}</span></label>
            <n-input type="password" v-model:value="tgToken" show-password-on="click" placeholder="123456:ABC-DEF..." />
          </div>
          <div class="field">
            <label>Chat ID <span class="muted small">{{ form.telegram_chat_id_set ? '（已加密保存，留空不变）' : '' }}</span></label>
            <n-input type="password" v-model:value="tgChatId" show-password-on="click" placeholder="数字 Chat ID" />
            <label v-if="form.telegram_configured || form.telegram_bot_token_set || form.telegram_chat_id_set" class="small muted">
              <input type="checkbox" v-model="clearTelegram" /> 清除 Telegram 凭据
            </label>
          </div>
          <div>
            <n-button size="tiny" :loading="testing === 'telegram'" :disabled="!form.enabled || !form.telegram_configured" @click="sendTest('telegram')">发送测试消息</n-button>
          </div>
        </div>
      </div>

      <div class="field">
        <label>每通道每日发送上限（1–100，含失败重试与测试）</label>
        <input class="num-input" style="max-width:160px" type="number" min="1" max="100" v-model.number="form.daily_limit" />
      </div>

      <div class="field">
        <label>触发推送的通知事件</label>
        <div class="events-grid">
          <label v-for="(label, key) in EVENT_LABELS" :key="key" class="event-check">
            <input type="checkbox" :checked="form.events.includes(key)" @change="toggleEvent(key, ($event.target as HTMLInputElement).checked)" />
            <span>{{ label }}</span>
          </label>
        </div>
      </div>

      <div class="actions">
        <n-button type="primary" size="small" attr-type="submit" :loading="saving">保存通知配置</n-button>
        <n-button size="small" @click="load">刷新发送记录</n-button>
      </div>
    </form>
  </n-card>

  <n-card title="最近通知投递记录" class="panel" v-if="monitorData">
    <div v-if="monitorData.notifications.length" class="table-scroll">
      <table>
        <thead><tr><th>入队时间</th><th>通道</th><th>类型</th><th>状态</th><th>尝试次数</th><th>错误</th></tr></thead>
        <tbody>
          <tr v-for="r in monitorData.notifications" :key="r.id">
            <td>{{ stamp(r.created_at, monitorData.timezone) }}</td>
            <td>{{ channelLabels[r.channel] || r.channel }}</td>
            <td>{{ r.kind === 'test' ? '手动测试' : '异常摘要' }}</td>
            <td><n-tag size="small" :type="r.status === 'accepted' ? 'success' : r.status === 'failed' ? 'error' : 'default'">{{ stateLabels[r.status] || r.status }}</n-tag></td>
            <td>{{ r.attempts }}</td>
            <td>{{ r.last_error ? errorLabel(r.last_error) : '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">暂无通知记录</div>
  </n-card>
</template>

<style scoped>
.form-grid { display: flex; flex-direction: column; gap: 14px; }
.toggle-row { display: flex; align-items: center; gap: 8px; font-weight: 500; font-size: 13px; }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.channel-box { display: flex; flex-direction: column; gap: 10px; border: 1px solid var(--border); border-radius: 8px; padding: 12px; background: var(--bg); }
.row-head { display: flex; align-items: center; justify-content: space-between; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field label { font-size: 13px; font-weight: 500; }
.num-input { height: 34px; padding: 0 10px; border-radius: 4px; border: 1px solid var(--border); background: var(--bg); color: inherit; }
.events-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.event-check { display: flex; align-items: center; gap: 6px; font-size: 13px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
@media (max-width: 720px) { .two-col, .events-grid { grid-template-columns: 1fr; } }
</style>
