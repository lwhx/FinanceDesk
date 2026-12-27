<script setup lang="ts">
import {pushAdvice} from '../readiness'
import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { NCard, NInput, NButton, NAlert, NTag } from 'naive-ui'
import { api, apiPut, ApiError } from '../api'
import { type MonitorStatus, channelLabels, stateLabels, errorLabel, stamp, noticeType, testBlock, pendingLabel, reportRoute, reportReadiness } from '../monitor'
import { sessions,sessionTitle } from '../marketSessions'
import { deliveryAdvice, deliveryLabels, type ReportDiagnostic } from '../publications'

type NotificationStatus = MonitorStatus & {
  report_diagnostics?: Record<string, ReportDiagnostic | null>
}

const EVENT_LABELS: Record<string, string> = {
  pre_market_missing: '盘前简报缺失',
  intraday_missing: '开盘分析缺失',
  report_missing: '盘后复盘缺失',
  calendar_missing: '交易日历缺失',
  mcp_publish: 'MCP 各时段投递失败',
  credential_deadline: 'Bearer 与 OAuth 分级到期提醒（30、7、1 天）',
  backup_drill: '近 30 天未通过恢复校验',
  oauth_refresh: 'OAuth 连续刷新失败',
  oauth_expiring: 'OAuth 刷新期限不足 7 天',
  oauth_expired: 'OAuth 授权已过期',
  disk_space: '磁盘空间不足',
  backup_failed: 'WebDAV 备份失败',
  backup_overdue: 'WebDAV 备份超期未完成',
  backup_retention: 'WebDAV 保留策略异常',
}

interface NotifyImpact {
  impact_revision: string
  affected: number
  trimmed?: number
  reports: number
  sending: number
}

interface NotifyForm {
  revision: string
  enabled: boolean
  serverchan_configured: boolean
  telegram_bot_token_set: boolean
  telegram_chat_id_set: boolean
  telegram_configured: boolean
  daily_limit: number
  events: string[]
  report_sessions: string[]
  report_updates: boolean
  report_excerpt: boolean
}

const form = ref<NotifyForm>({
  revision: '',
  enabled: false,
  serverchan_configured: false,
  telegram_bot_token_set: false,
  telegram_chat_id_set: false,
  telegram_configured: false,
  daily_limit: 5,
  events: Object.keys(EVENT_LABELS),
  report_sessions: [], report_updates: false, report_excerpt: false,
})

const sendkey = ref('')
const clearServerchan = ref(false)
const tgToken = ref('')
const tgChatId = ref('')
const clearTelegram = ref(false)

const monitorData = ref<NotificationStatus | null>(null)
const previewSession=ref<typeof sessions[number]['id']>('post_market')
const example=ref<{sample:boolean;title?:string;body?:string;version?:number}>()
const simulating=ref(false),simulationFailed=ref(false)
let simulation=0
watch([previewSession,()=>form.value.report_excerpt],()=>{
  simulation++;example.value=undefined;simulating.value=false;simulationFailed.value=false
},{flush:'sync'})
const advice=computed(()=>pushAdvice(previewSession.value,form.value,
  !clearServerchan.value&&(form.value.serverchan_configured||!!sendkey.value.trim()),
  example.value?.version??1,monitorData.value?.channels.serverchan?.attempts_today,monitorData.value?.worker_running))
async function simulate(){
  const seq=++simulation
  simulating.value=true;simulationFailed.value=false;example.value=undefined
  try{
    const result=await api<NonNullable<typeof example.value>>('/settings/notifications/report-preview?session='+previewSession.value+'&excerpt='+form.value.report_excerpt)
    if(seq===simulation)example.value=result
  }catch{if(seq===simulation)simulationFailed.value=true}
  finally{if(seq===simulation)simulating.value=false}
}
const reports = computed(()=>sessions.map(session=>({
  ...session, delivery:monitorData.value?.report_diagnostics?.[session.id],
})))
function selectReports(all:boolean) {
  // Never change the external sender, credentials, excerpts or alerts implicitly.
  form.value.report_sessions = all ? sessions.map(s=>s.id) : ['post_market']
}
const routes=computed(()=>monitorData.value?sessions.map(s=>({...s,...reportRoute(monitorData.value!,s.id)})):[])
const lastTest=computed(()=>monitorData.value?.notifications.find(n=>n.channel==='serverchan'&&n.kind==='test'))
const lastReport = computed(()=>monitorData.value?.notifications.find(n=>n.channel==='serverchan'&&n.kind==='report'))
const loaded = ref(false)
const loading = ref(false)
const conflict = ref(false)
const stale = computed(() => conflict.value || !!(monitorData.value?.notify_revision &&
  monitorData.value.notify_revision !== form.value.revision))
const saved = ref('')
const saving = ref(false)
const dirty = computed(() => JSON.stringify(form.value)!==saved.value || !!sendkey.value.trim()
  || !!tgToken.value.trim() || !!tgChatId.value.trim() || clearServerchan.value || clearTelegram.value)
const refreshError = ref('')
const testId = ref<number>()
const currentTest = computed(() => monitorData.value?.notifications.find(n => n.id===testId.value))
let pollTimer: ReturnType<typeof setTimeout> | undefined
let sequence=0
let disposed=false
const testing = ref('')
const error = ref('')
const notice = ref('')

const errorLabels: Record<string, string> = {
  notification_queue_changed: '待发批次已发生变化，本次未保存。请重新保存并核对最新影响。',
  invalid_serverchan_sendkey: 'Server酱 SendKey 格式不正确（支持 SCT、sctp 和 scx-）',
  invalid_report_sessions: '请重新选择报告时段。',
  invalid_telegram_bot_token: 'Telegram Bot Token 格式不正确',
  invalid_telegram_chat_id: 'Telegram Chat ID 必须为数字 ID（群组可带负号）',
  incomplete_telegram_config: 'Telegram Bot Token 与 Chat ID 必须同时配置',
  invalid_notify_daily_limit: '每日上限必须在 1–100 之间',
}

function fmtErr(e: unknown, fallback: string) {
  const msg = e instanceof Error ? e.message : fallback
  return errorLabels[msg] || errorLabel(msg)
}

function acceptConfig(cfg:NotifyForm) {
  form.value = cfg
  saved.value = JSON.stringify(cfg)
  conflict.value = false
  testId.value = undefined
  sendkey.value = tgToken.value = tgChatId.value = ''
  clearServerchan.value = clearTelegram.value = false
}

async function load() {
  if (loading.value || saving.value || testing.value) return
  if (loaded.value && dirty.value && !window.confirm('重新载入将放弃当前页面尚未保存的修改，包括新填写的凭据。继续吗？')) return
  loading.value = true
  error.value = notice.value = ''
  clearTimeout(pollTimer)
  ++sequence
  try {
    const [cfg, mon] = await Promise.all([
      api<NotifyForm>('/settings/notifications'),
      api<NotificationStatus>('/monitor'),
    ])
    if(!Array.isArray(cfg.report_sessions)) throw new Error('后端尚不支持报告订阅。请核对系统健康页中的版本，升级后重新加载。')
    if(!cfg.revision) throw new Error('服务端暂不支持通知配置版本核对，请前往系统健康检查当前版本。')
    if(disposed)return
    acceptConfig(cfg)
    refreshError.value = ''
    loaded.value = true
    monitorData.value = mon
  } catch (e) {
    error.value = fmtErr(e, '加载消息通知配置失败')
  } finally {
    loading.value = false
    if(loaded.value) scheduleRefresh()
  }
}

function scheduleRefresh() {
  clearTimeout(pollTimer)
  if(disposed)return
  const pending=monitorData.value?.notifications.some(row => row.status==='sending' ||
    (row.status==='pending' && !row.attempts))
  pollTimer=setTimeout(() => void refresh(),pending && !refreshError.value ? 2500 : 15000)
}

async function refresh() {
  const id=++sequence
  clearTimeout(pollTimer)
  try {
    const next=await api<NotificationStatus>('/monitor')
    if(disposed||id!==sequence)return
    monitorData.value=next
    refreshError.value=''
  } catch(e) {
    if(!disposed&&id===sequence)refreshError.value=fmtErr(e,'状态刷新失败')
  } finally {
    if(id===sequence)scheduleRefresh()
  }
}

function blocked(channel:string) {
  if(!loaded.value || loading.value) return '正在读取配置'
  if(stale.value) return '请重新载入最新配置后再测试'
  if(dirty.value) return '请先保存更改，再测试当前配置'
  return testBlock(monitorData.value,channel)
}

function toggleEvent(key: string, checked: boolean) {
  const next = new Set(form.value.events)
  if (checked) next.add(key)
  else next.delete(key)
  form.value.events = Array.from(next)
}

async function save() {
  if(saving.value || testing.value || !loaded.value || loading.value || stale.value)return
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const payload: Record<string, unknown> = {
      revision: form.value.revision,
      enabled: form.value.enabled,
      daily_limit: Number(form.value.daily_limit),
      report_sessions: form.value.report_sessions,
      report_updates: form.value.report_updates,
      report_excerpt: form.value.report_excerpt,
      events: form.value.events,
      clear_serverchan: clearServerchan.value,
      clear_telegram: clearTelegram.value,
    }
    if (sendkey.value.trim()) payload.serverchan_sendkey = sendkey.value.trim()
    if (tgToken.value.trim()) payload.telegram_bot_token = tgToken.value.trim()
    if (tgChatId.value.trim()) payload.telegram_chat_id = tgChatId.value.trim()
    const impact = await api<NotifyImpact>('/settings/notifications/preview',payload)
    if (!impact.impact_revision) throw new Error('未能核对队列状态，请刷新后重试。')
    if (disposed || stale.value) return
    if (impact.affected || impact.trimmed) {
      const prompt = (impact.affected ? '本次修改会让 '+impact.affected+' 批通知过期并停止重试，其中报告通知 '+impact.reports+' 批。' : '')
        + (impact.trimmed ? '有 '+impact.trimmed+' 批混合告警将移除退订或已恢复的项目，其他项目继续发送。' : '')
        + (impact.sending ? '已有 '+impact.sending+' 批正在发送，可能仍会送达。' : '')
        + '确定保存吗？'
      if (!window.confirm(prompt)) return
    }
    acceptConfig(await apiPut<NotifyForm>('/settings/notifications', {...payload,impact_revision:impact.impact_revision}))
    notice.value = '消息通知配置已保存并即时生效。'
    await refresh()
  } catch (e) {
    if(e instanceof ApiError && e.detail==='notification_settings_changed') {
      conflict.value=true
      await refresh()
    } else {
      error.value = fmtErr(e, '保存通知配置失败')
    }
  } finally {
    saving.value = false
  }
}

async function sendTest(channel: string) {
  if(testing.value || saving.value || blocked(channel))return
  testId.value=undefined
  testing.value = channel
  error.value = ''
  notice.value = ''
  try {
    const response=await api<{id:number}>('/monitor/test/' + encodeURIComponent(channel), {})
    testId.value=response.id
    await refresh()
  } catch (e) {
    error.value = fmtErr(e, '测试消息发送失败')
    await refresh()
  } finally {
    testing.value = ''
  }
}

onMounted(() => void load())
onBeforeUnmount(() => {disposed=true;sequence++;clearTimeout(pollTimer)})
</script>

<template>
  <n-alert v-if="error" type="error" closable @close="error = ''">{{ error }}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice = ''">{{ notice }}</n-alert>

  <n-alert v-if="refreshError" type="warning">投递状态可能已过期。{{refreshError}}</n-alert>
  <n-alert v-if="testId" :type="currentTest?.status==='accepted'?'success':currentTest?.status==='failed'?'error':'info'">
    测试 #{{testId}} · {{currentTest ? stateLabels[currentTest.status] : '已入队，正在查询结果'}}
    <span v-if="currentTest?.last_error"> · {{errorLabel(currentTest.last_error)}}</span>
    <span v-if="currentTest?.status==='accepted'">。请在微信或 App 确认是否收到。</span>
  </n-alert>
  <n-button v-if="!loaded && error" :loading="loading" @click="load">重新加载</n-button>
  <n-alert v-if="loaded && stale" type="warning" title="其他页面已更改通知配置">
    当前表单已过期，未覆盖新设置。请重新载入并核对最新订阅，再修改和保存。
    <n-button size="small" :loading="loading" :disabled="saving || !!testing" @click="load">重新载入最新配置</n-button>
  </n-alert>
  <n-card v-if="loaded" title="消息通知配置" class="panel">
    <template #header-extra>
      <n-tag size="small" :type="dirty ? 'warning' : form.enabled ? 'success' : 'default'">{{ dirty ? '有未保存的更改' : form.enabled ? '已启用' : '已停用' }}</n-tag>
    </template>
    <form @submit.prevent="save">
      <fieldset class="form-grid" :disabled="saving || !!testing || loading">
      <label class="toggle-row">
        <input type="checkbox" v-model="form.enabled" />
        <span>启用外发通知</span>
      </label>

      <div class="two-col">
        <div class="channel-box">
          <div class="row-head">
            <strong>Server酱</strong>
            <n-tag size="small" :type="form.serverchan_configured ? 'success' : 'default'">
              {{ form.serverchan_configured ? '已保存凭据' : '未配置' }}
            </n-tag>
          </div>
          <div class="field">
            <label>SendKey <span class="muted small">{{ form.serverchan_configured ? '（已加密保存，留空不变）' : '' }}</span></label>
            <n-input type="password" v-model:value="sendkey" show-password-on="click" :disabled="clearServerchan" :input-props="{autocomplete:'new-password','aria-label':'Server酱 SendKey'}" placeholder="SCT…、sctp… 或 scx-…" />
            <label v-if="form.serverchan_configured" class="small muted">
              <input type="checkbox" v-model="clearServerchan" /> 清除 Server酱凭据
            </label>
          </div>
          <div>
            <div class="usage" v-if="monitorData">今日请求 {{ monitorData.channels.serverchan.attempts_today }} / {{ monitorData.channels.serverchan.daily_limit }}</div>
            <n-button size="small" :loading="testing === 'serverchan'" :disabled="!!blocked('serverchan')" @click="sendTest('serverchan')">发送测试消息</n-button>
            <p class="muted small" v-if="blocked('serverchan')">{{blocked('serverchan')}}</p>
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
            <div class="usage" v-if="monitorData">今日请求 {{ monitorData.channels.telegram.attempts_today }} / {{ monitorData.channels.telegram.daily_limit }}</div>
            <n-button size="small" :loading="testing === 'telegram'" :disabled="!!blocked('telegram')" @click="sendTest('telegram')">发送测试消息</n-button>
            <p class="muted small" v-if="blocked('telegram')">{{blocked('telegram')}}</p>
          </div>
        </div>
      </div>

      <div class="field">
        <label>每通道每日发送上限（1–100，含失败重试与测试）</label>
        <input class="num-input" style="max-width:160px" type="number" min="1" max="100" v-model.number="form.daily_limit" />
      </div>

      <section class="subscriptions">
        <details>
          <summary>Server酱 日报模拟预览 · 不发送、不扣额度</summary>
          <label>选择时段 <select v-model="previewSession">
            <option v-for="s in sessions" :key="s.id" :value="s.id">{{s.title}}</option>
          </select></label>
          <n-button size="small" :loading="simulating" @click="simulate">模拟最近正式稿</n-button>
          <p>按当前表单估算 · {{advice}}。未保存的设置不会生效，模拟不验证密钥，不会补发旧版。</p>
          <p v-if="simulationFailed" role="alert">无法读取正式稿，请重试。</p>
          <p v-else-if="example&&!example.sample">该时段暂无正式稿，尚无可预览内容。</p>
          <template v-else-if="example?.sample">
            <p>标题 · {{example.title}}</p>
            <pre>{{example.body}}</pre>
            <p class="muted small">正文只展示符合推送条件的字段，是否包含市场结论取决于下方选择和原始核实状态。</p>
          </template>
        </details>
        <strong>报告发布通知 · 仅 Server酱</strong>
        <ol class="small">
          <li>启用外发并保存 SendKey · {{monitorData?.channels.serverchan?.state==='configured'?'已配置':'请检查通道状态'}}</li>
          <li>选择时段并保存 · 已保存 {{monitorData?.report_sessions?.length??'—'}} 个时段{{dirty?'，当前还有未保存修改':''}}</li>
          <li>先核对测试消息，再检查新报告投递 · {{lastReport?'最近报告已有记录，见下方回执':'最近记录内暂无报告投递'}}。请在微信确认收件。</li>
        </ol>
        <div v-if="monitorData" class="summary-live">
          <b>当前生效</b> · {{reportReadiness(monitorData)}}
          <n-alert v-if="!monitorData.report_sessions?.length" type="warning">尚未订阅任何日报。测试成功和缺报告警都不会自动开启日报推送。</n-alert>
          <div v-for="s in routes.filter(r=>r.subscribed)" :key="s.id">
            <strong>{{s.title}}</strong> · {{s.step}}
            <small v-if="s.receipt&&!monitorData.report_diagnostics?.[s.id]"> · 最近回执 {{s.receipt.trade_date}} V{{s.receipt.version}} {{stateLabels[s.receipt.status]}} {{s.receipt.last_error?errorLabel(s.receipt.last_error):''}}</small>
          </div>
          <p>订阅时段 · {{sessions.filter(s=>monitorData?.report_sessions?.includes(s.id)).map(s=>s.title).join('、')||'无'}} · 修订版{{monitorData.report_updates?'已开启':'已关闭'}}</p>
          <p>最近测试 · {{lastTest?stamp(lastTest.created_at)+' '+stateLabels[lastTest.status]:'近期无测试记录'}} {{lastTest?.last_error?errorLabel(lastTest.last_error):''}}</p>
          <p v-for="slot in monitorData.report_sessions" :key="slot">{{sessionTitle(slot)}} · 最新正式归档 {{monitorData.latest_by_session[slot]||'暂无'}}
            · 近期平台受理 {{monitorData.notifications.filter(n=>n.kind==='report'&&n.channel==='serverchan'&&n.report_type===slot&&n.status==='accepted').length}} 条（仅统计下方回执，微信收件需另行确认）</p>
          <p v-if="lastReport">最近一条报告通知 · {{noticeType(lastReport)}} · {{stateLabels[lastReport.status]}}</p>
          <p v-else>最近 50 条记录中没有报告通知。上线前的历史报告和重复提交不会自动补发。</p>
        </div>
        <section class="diagnostic" v-if="monitorData?.report_diagnostics">
          <strong>各时段最近正式报告的推送结果</strong>
          <p class="small muted">当前订阅影响后续发布。下列回执对应各时段的最新正式版本。平台受理仅表示请求已被接收，微信收件需单独确认。</p>
          <div class="events-grid">
            <div v-for="s in reports" :key="s.id">
              <b>{{s.title}}</b>
              <p v-if="monitorData.report_sessions?.length&&!monitorData.report_sessions.includes(s.id)">当前未订阅</p>
              <template v-if="s.delivery">
                <p>{{s.delivery.trade_date}} · V{{s.delivery.version}}</p>
                <p v-if="['disabled','no_key','unsubscribed','updates_disabled'].includes(s.delivery.status)">该版未发送 · {{deliveryAdvice(s.delivery.status)}}</p>
                <p v-else>{{deliveryLabels[s.delivery.status]||'状态未知'}}<template v-if="s.delivery.attempts!=null"> · 请求 {{s.delivery.attempts}} 次</template></p>
                <p class="small" v-if="s.delivery.last_error">{{errorLabel(s.delivery.last_error)}}</p>
                <p v-if="!['disabled','no_key','unsubscribed','updates_disabled'].includes(s.delivery.status)" class="muted small">{{deliveryAdvice(s.delivery.status)}}</p>
                <p v-if="s.delivery.superseded_count" class="small">同日同时段已有 {{s.delivery.superseded_count}} 批旧版通知因新版受理而停止重试。</p>
              </template>
              <p v-else class="muted small">暂无正式报告</p>
            </div>
          </div>
        </section>
        <div class="actions">
          <strong>选择报告时段</strong>
          <n-button attr-type="button" size="small" :disabled="stale || loading || saving || !!testing" @click="selectReports(false)">仅盘后复盘</n-button>
          <n-button attr-type="button" size="small" :disabled="stale || loading || saving || !!testing" @click="selectReports(true)">全部时段</n-button>
        </div>
        <p class="small muted">快捷选择仅修改下方勾选。核对外发开关、SendKey 和时段后保存，下一份符合条件的新归档才会推送。历史报告不会自动补发。</p>
        <div class="events-grid">
          <label v-for="s in sessions" :key="s.id" class="event-check">
            <input type="checkbox" v-model="form.report_sessions" :value="s.id" />
            {{ s.title }}发布
          </label>
        </div>
        <label class="event-check"><input type="checkbox" v-model="form.report_updates" />所选报告更新版本时也通知</label>
        <label class="event-check"><input type="checkbox" v-model="form.report_excerpt" />附上已核实的市场结论（最多 120 字）</label>
        <p class="muted small">正式报告归档后发送市场统计和登录链接。预检、测试、重复提交均不推送。请核对站点访问地址，启用结论前请确认文字适合外发。</p>
        <n-alert v-if="!form.report_sessions.length && form.enabled" type="warning">当前表单未选择报告时段。若需要收盘复盘通知，请勾选「盘后复盘发布」并保存。仅开启异常告警不会订阅报告。</n-alert>
        <n-alert v-if="form.report_sessions.length && !form.enabled" type="warning">请打开「启用外发通知」后保存。</n-alert>
        <n-alert v-else-if="form.report_sessions.length && (clearServerchan || (!form.serverchan_configured && !sendkey.trim()))" type="warning">请填写 Server酱 SendKey，Telegram 不会收到报告内容。</n-alert>
        <n-alert v-if="form.report_sessions.length>form.daily_limit" type="warning">本地每日上限低于所选时段数，超限消息会延后发送。</n-alert>
      </section>
      <div class="field">
        <strong>异常告警 · 所有已启用通道</strong>
        <p class="muted small" v-if="!monitorData?.enabled">本地监控已停用，异常告警暂停。报告发布和手动测试仍可使用。</p>
        <p class="muted small" v-else>仅推送新异常。灰色项目需先在「系统健康」中开启对应规则。</p>
        <div class="events-grid">
          <label v-for="(label, key) in EVENT_LABELS" :key="key" class="event-check" :class="{inactive: !monitorData?.rules[key]}">
            <input type="checkbox" :checked="form.events.includes(key)" @change="toggleEvent(key, ($event.target as HTMLInputElement).checked)" />
            <span>{{ label }}<small v-if="form.events.includes(key)&&monitorData&&(!monitorData.enabled||!monitorData.rules[key])">（检查未开启）</small></span>
          </label>
        </div>
      </div>

      <p class="muted small" v-if="stale" role="alert">配置已更新，重新载入后才能保存。</p>
      <p class="muted small" v-else>保存前核对待发队列。新增订阅保留原有批次，退订时仅移除相关告警。更换凭据或停用外发时请核对过期批数。</p>
      <div class="actions">
        <n-button type="primary" size="small" attr-type="submit" :disabled="stale || loading || !!testing" :loading="saving">保存通知配置</n-button>
        <n-button size="small" :loading="loading" :disabled="saving || !!testing" @click="load">重新载入配置</n-button>
        <n-button size="small" @click="refresh">刷新发送记录</n-button>
      </div>
      </fieldset>
    </form>
  </n-card>

  <n-card title="最近通知投递记录" class="panel" v-if="monitorData">
    <p class="muted small">状态自动刷新。平台已受理仅表示服务端接收了请求。若手机未收到，请查看平台推送日志和接收通道。</p>
    <div v-if="monitorData.notifications.length" class="table-scroll deliveries">
      <table>
        <thead><tr><th>入队时间</th><th>通道</th><th>类型</th><th>状态</th><th>尝试次数</th><th>结果与下次重试</th></tr></thead>
        <tbody>
          <tr v-for="r in monitorData.notifications" :key="r.id">
            <td data-label="入队时间">{{ stamp(r.created_at, monitorData.timezone) }}</td>
            <td data-label="通道">{{ channelLabels[r.channel] || r.channel }}</td>
            <td data-label="类型">{{ noticeType(r) }}</td>
            <td data-label="状态"><n-tag size="small" :type="r.status === 'accepted' ? 'success' : r.status === 'failed' ? 'error' : 'default'">{{ stateLabels[r.status] || r.status }}</n-tag></td>
            <td data-label="尝试次数">{{ r.attempts }}</td>
            <td data-label="结果">{{ r.last_error ? errorLabel(r.last_error) : '—' }}
              <div v-if="r.status==='pending'" class="muted small">{{ pendingLabel(r,monitorData) }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty">暂无通知记录</div>
  </n-card>
</template>

<style scoped>
.diagnostic .events-grid{margin-top:8px}
.diagnostic .events-grid>div{border:1px solid var(--border);border-radius:6px;padding:10px;min-width:0;overflow-wrap:anywhere}
.diagnostic .events-grid p{margin-top:4px}

.summary-live { padding:12px;border-left:3px solid var(--accent);line-height:1.8;font-size:13px;overflow-wrap:anywhere }
.subscriptions { border-block: 1px solid var(--border); display:grid; gap:10px; padding:16px 0 }
.subscriptions p,.field p { margin:0; line-height:1.6 }
.usage { margin:0 0 8px; font-size:13px; font-variant-numeric:tabular-nums }
.inactive { color:var(--muted) }
.channel-box > div:last-child { margin-top:auto }
.channel-box { min-width:0; overflow-wrap:anywhere }
.form-grid { padding:0; margin:0; min-width:0; border:0; display: flex; flex-direction: column; gap: 14px; }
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
@media (max-width: 720px) {
  .two-col, .events-grid { grid-template-columns: 1fr }
  .deliveries table,.deliveries tbody { display:block }
  .deliveries thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%) }
  .deliveries tr { display:block; margin:10px 0; border:1px solid var(--border); border-radius:8px; padding:8px 12px }
  .deliveries td { display:grid; grid-template-columns:66px minmax(0,1fr); border:0; padding:4px 0; max-width:none }
  .deliveries td::before { content:attr(data-label); color:var(--muted) }
  .deliveries td>* { grid-column:2; justify-self:start }
  .channel-box .small { margin:6px 0 }
}
</style>
