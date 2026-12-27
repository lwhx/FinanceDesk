<script setup lang="ts">
import {windowDays} from '../publicationWindow'
import { watch, computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { NCard, NButton, NTag, NAlert, NInput } from 'naive-ui'
import { api, apiPut } from '../api'
import {gapBreakdown,type PublicationData} from '../publications'
import {incidentTimeline} from '../business'
import CalendarWarnings from './CalendarWarnings.vue'
import { activeIncidentGroups, type MonitorStatus, channelLabels, stateLabels, errorLabel, stamp, bytes, noticeType, testBlock, pendingLabel, reportReadiness } from '../monitor'

const emit = defineEmits<{calendar:[year?:number];publications:[]}>()

const RULE_LABELS: Record<string, string> = {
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
  disk_space: '磁盘剩余空间告警',
  backup_failed: 'WebDAV 备份失败',
  backup_overdue: 'WebDAV 备份超期',
  backup_retention: 'WebDAV 保留策略异常',
}

interface MonitorForm {
  revision?: string
  enabled: boolean
  pre_market_deadline: string
  intraday_deadline: string
  report_deadline: string
  disk_used_pct: number
  min_free_mib: number
  rules: Record<string, boolean>
}

const data = ref<MonitorStatus | null>(null)
const gaps=ref<ReturnType<typeof gapBreakdown>>()
const form = ref<MonitorForm>({
  enabled: true,
  pre_market_deadline: '09:15',
  intraday_deadline: '10:15',
  report_deadline: '21:30',
  disk_used_pct: 90,
  min_free_mib: 512,
  rules: Object.fromEntries(Object.keys(RULE_LABELS).map(k => [k, true])),
})
const busy = ref(false)
const saving = ref(false)
const error = ref('')
const notice = ref('')
const testing = ref('')
const activeOnly = ref(true)
let timer: ReturnType<typeof setInterval> | undefined
let disposed = false
const loaded=ref(false)
const configChanged=ref(false)

const stale = computed(() => !data.value?.last_check || Date.now() / 1000 - data.value.last_check > 180)
const reliable = computed(()=>data.value?.enabled && data.value.worker_running && !stale.value && !data.value.config_error && !data.value.last_error)
const groups = computed(()=>data.value ? activeIncidentGroups(data.value) : [])
const calendarYear = computed(()=>{
  const date = data.value?.incidents.find(r=>r.kind==='calendar_missing' && r.state==='active')?.subject
  return date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? Number(date.slice(0,4)) : undefined
})
const timeline=computed(()=>incidentTimeline(data.value?.incidents??[]).filter(i=>!activeOnly.value||i.active))
const incidents = computed(() => data.value?.incidents.filter(x => !activeOnly.value || x.state === 'active') || [])
function state(s: string) { return stateLabels[s] || s }

async function load(statusOnly=false) {
  if (busy.value || disposed) return
  busy.value = true
  try {
    const range=windowDays.value
    const [value, summary, cfg] = await Promise.all([
      api<MonitorStatus>('/monitor'),
      api<PublicationData>('/publications?days='+range).then(d=>gapBreakdown(d.rows)).catch(()=>undefined),
      statusOnly && loaded.value ? null : api<MonitorForm>('/settings/monitor'),
    ])
    if (!disposed) {
      gaps.value=windowDays.value===range?summary:undefined
      data.value = value
      if(cfg){form.value = cfg;loaded.value = true;configChanged.value=false}
      error.value = ''
    }
  } catch (e) {
    if (!disposed) {
      gaps.value=undefined
      data.value = null
      error.value = errorLabel(e instanceof Error ? e.message : '无法读取监控状态')
    }
  } finally {
    busy.value = false
  }
}

async function saveMonitor() {
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    form.value = await apiPut<MonitorForm>('/settings/monitor', {
      revision: form.value.revision,
      enabled: form.value.enabled,
      pre_market_deadline: form.value.pre_market_deadline.trim(),
      intraday_deadline: form.value.intraday_deadline.trim(),
      report_deadline: form.value.report_deadline.trim(),
      disk_used_pct: Number(form.value.disk_used_pct),
      min_free_mib: Number(form.value.min_free_mib),
      rules: form.value.rules,
    })
    notice.value = '系统监控配置已保存并立即生效。'
    data.value = await api<MonitorStatus>('/monitor')
  } catch (e) {
    configChanged.value=e instanceof Error && e.message==='monitor_settings_changed'
    error.value = configChanged.value ? '监控设置已在其他页面修改，请重新载入后核对。' : errorLabel(e instanceof Error ? e.message : '保存监控配置失败')
  } finally {
    saving.value = false
  }
}

async function test(channel: string) {
  if (testing.value) return
  testing.value = channel
  error.value = ''
  notice.value = ''
  try {
    await api('/monitor/test/' + encodeURIComponent(channel), {})
    if (!disposed) {
      notice.value = '测试消息已入队，请查看下方通知记录。平台受理不等于手机已收到。'
      await load(true)
    }
  } catch (e) {
    if (!disposed) error.value = errorLabel(e instanceof Error ? e.message : '启动测试失败')
  } finally {
    testing.value = ''
  }
}

watch(windowDays,()=>{gaps.value=undefined;if(!busy.value)void load(true)})
onMounted(() => {
  void load()
  timer = setInterval(() => void load(true), 15000)
})
onBeforeUnmount(() => {
  disposed = true
  if (timer !== undefined) clearInterval(timer)
})
</script>

<template>
  <n-card title="系统健康" class="panel">
    <template #header-extra><n-button size="small" :loading="busy" @click="load(true)">刷新状态</n-button></template>
    <p v-if="gaps">近 {{windowDays}} 天 · 计划内超期缺报 {{gaps.missing}} · 计划待核对 {{gaps.unconfirmed}}
      <n-button size="tiny" @click="emit('publications')">核对发布记录</n-button></p>
    <p v-else-if="!busy">未取得近 {{windowDays}} 天缺报统计。</p>
    <n-alert v-if="error" type="error" :show-icon="false">{{ error }}</n-alert>
    <n-alert v-if="notice" type="success" :show-icon="false">{{ notice }}</n-alert>
    <template v-if="data">
      <n-alert v-if="data.config_error" type="error">监控配置异常：{{ data.config_error }}</n-alert>
      <n-alert v-else-if="!data.enabled" type="info" :show-icon="false">本地监控已停用，可在下方监控配置中随时开启。</n-alert>
      <n-alert v-else-if="!data.worker_running || data.last_error || stale" type="warning" :show-icon="false">监控尚无近期成功检查或检查失败，请核查服务。不能据此认为系统健康。</n-alert>
      <div class="monitor-grid">
        <div><span>SQLite 读取</span><strong>{{ data.database === 'readable' ? '可读' : '未知' }}</strong><small>非全库完整性扫描</small></div>
        <div><span>{{reliable?'当前异常':'上次未恢复'}}</span><strong>{{ data.active_count }}</strong><small>{{ reliable ? '最近检查结果' : '历史记录，状态待确认' }}</small></div>
        <div><span>磁盘已用</span><strong>{{ data.disk?.used_pct == null ? '—' : data.disk.used_pct + '%' }}</strong><small>阈值 {{ data.disk_used_threshold_pct }}%</small></div>
        <div><span>磁盘可用</span><strong>{{ bytes(data.disk?.free_bytes) }}</strong><small>最低阈值 {{ data.min_free_mib }} MiB</small></div>
        <div><span>最近盘后交易日</span><strong>{{ data.latest_report_date || '—' }}</strong><small>盘前 {{data.latest_by_session.pre_market || '—'}} · 盘中 {{data.latest_by_session.intraday || '—'}}</small></div>
        <div><span>最近检查（{{ data.timezone }}）</span><strong class="stamp">{{ stamp(data.last_check, data.timezone) }}</strong><small>盘后截止 {{ data.report_deadline }}</small></div>
      </div>
      <n-alert v-if="groups.length" class="active-summary" type="warning" :show-icon="false"
        :title="reliable?'未恢复异常分类':'上次未恢复记录 · 当前状态待确认'">
        <div class="incident-group" v-for="group in groups" :key="group.title">
          <strong>{{group.title}} · {{group.count}} 条</strong>
          <span>{{group.hint}}</span>
          <n-button size="small" v-if="group.action==='publications'" @click="emit('publications')">查看自动发布中心</n-button>
          <n-button size="small" v-if="group.action==='calendar'" @click="emit('calendar',calendarYear)">核对交易日历</n-button>
        </div>
        <a href="#incident-log">查看异常记录</a>
      </n-alert>
      <CalendarWarnings :future="data.future_missing" :boundary="data.year_boundary" @calendar="year=>emit('calendar',year)" />
      <p class="muted small">仅检查本地 SQLite、日报截止与日历、最近一次已记录的 MCP 投递、WebDAV 备份记录及数据库所在磁盘。报告发布通知由「系统管理 → 消息通知」单独订阅。应用或服务器完全宕机时须依赖外部监控。</p>
    </template>
    <div v-else-if="busy" class="empty">正在读取状态…</div>
  </n-card>

  <n-card v-if="loaded" title="监控阈值与告警规则" class="panel">
    <n-button v-if="configChanged" size="small" :disabled="busy || saving" @click="load()">载入最新配置并放弃当前修改</n-button>
    <form class="cfg-form" @submit.prevent="saveMonitor">
      <label class="toggle-row">
        <input type="checkbox" v-model="form.enabled" />
        <span>启用后台本地监控检查（保存后动态生效）</span>
      </label>
      <div class="three-col">
        <div class="field">
          <label>盘前简报截止时间</label>
          <n-input v-model:value="form.pre_market_deadline" placeholder="09:15" />
        </div>
        <div class="field">
          <label>开盘分析截止时间</label>
          <n-input v-model:value="form.intraday_deadline" placeholder="10:15" />
        </div>
        <div class="field">
          <label>盘后复盘截止时间</label>
          <n-input v-model:value="form.report_deadline" placeholder="21:30" />
        </div>
        <div class="field">
          <label>磁盘已用告警阈值（50–99%）</label>
          <input class="num-input" type="number" min="50" max="99" v-model.number="form.disk_used_pct" />
        </div>
        <div class="field">
          <label>磁盘最低剩余空间（MiB）</label>
          <input class="num-input" type="number" min="0" max="1000000" v-model.number="form.min_free_mib" />
        </div>
      </div>
      <div class="field">
        <p class="muted small">使用站点时区 {{data?.timezone || 'Asia/Shanghai'}}。盘前和盘中缺报检查默认关闭，请在投递任务就绪后勾选。缺报检查与「自动发布中心」的统计范围独立。若只投递盘后复盘，请核对是否仍需盘前、开盘缺报告警。修改截止时间不会创建或变更投递任务。</p>
        <label>启用的告警检查规则</label>
        <div class="rules-grid">
          <label v-for="(label, key) in RULE_LABELS" :key="key" class="rule-item">
            <input type="checkbox" v-model="form.rules[key]" />
            <span>{{ label }}</span>
          </label>
        </div>
      </div>
      <div>
        <n-button type="primary" size="small" attr-type="submit" :loading="saving">保存监控配置</n-button>
      </div>
    </form>
  </n-card>

  <template v-if="data">
    <n-card title="通知渠道状态" class="panel">
      <p class="muted">通知渠道凭据可在“系统管理 → 消息通知”中配置，网页不会回传密钥或接收者 ID。</p>
      <n-alert v-if="data.channels.serverchan?.state==='configured' && !data.report_sessions?.length" type="warning">
        {{reportReadiness(data)}}。请到「消息通知」勾选所需时段并保存。
      </n-alert>
      <div class="channel-grid">
        <article v-for="(channel, key) in data.channels" :key="key">
          <div class="monitor-row">
            <strong>{{ channelLabels[key] || key }}</strong>
            <n-tag size="small" :type="channel.state === 'configured' ? 'success' : channel.state === 'invalid' ? 'error' : 'default'">{{ state(channel.state) }}</n-tag>
          </div>
          <p class="muted small">今日请求次数 {{ channel.attempts_today }} / {{ channel.daily_limit }}（包含失败及测试）</p>
          <small v-if="testBlock(data,String(key))">{{testBlock(data,String(key))}}</small>
          <n-button size="small" :disabled="!!testing || !!testBlock(data,String(key))" :loading="testing === key" @click="test(key)">发送测试通知</n-button>
        </article>
      </div>
    </n-card>

    <n-card id="incident-log" title="异常记录" class="panel">
      <template #header-extra><label class="check"><input type="checkbox" v-model="activeOnly">仅未恢复</label></template>
      <p class="small muted">明细最多显示 100 条，未恢复记录优先。{{reliable?'':'当前无法确认监控状态，以下为历史记录。'}}</p>
      <details v-if="timeline.length" open>
        <summary>合并同一告警并跟踪恢复 · {{timeline.length}} 组</summary>
        <p class="muted small">按同一规则、对象及事件标识去重，保留以下原始记录。仅统计本页历史，过期未计入恢复。缺报告警按监控规则触发，计划待核对也可能告警。计划内超期数量见上方近 {{windowDays}} 天统计。</p>
        <div class="table-scroll capped"><table>
          <thead><tr><th>最近告警</th><th>发生次数</th><th>当前状态</th><th>已恢复次数</th><th>最近恢复时间</th></tr></thead>
          <tbody><tr v-for="t in timeline" :key="t.latest.id"><td>{{t.latest.message}}</td><td>{{t.episodes}}</td>
            <td>{{state(t.latest.state)}}</td><td>{{t.recovered}}</td><td>{{stamp(t.lastRecovery,data.timezone)}}</td></tr></tbody>
        </table></div>
      </details>
      <div v-if="incidents.length" class="table-scroll capped">
        <table>
          <thead><tr><th>异常</th><th>首次检测</th><th>最近检测</th><th>状态</th><th>结束时间</th></tr></thead>
          <tbody>
            <tr v-for="r in incidents" :key="r.id">
              <td>{{ r.message }}
                <div v-if="['pre_market_missing','intraday_missing','report_missing'].includes(r.kind)">
                  <template v-if="r.state==='active'">仅同日同时段正式归档或确认休市可恢复。补录后等下一轮监控复核，超出 7 天窗口标记过期。<n-button size="tiny" @click="emit('publications')">核对发布记录</n-button></template>
                  <template v-else>{{r.state==='resolved'?'已归档或已确认休市':'超出窗口或规则已停用，未确认补录'}}</template>
                </div>
              </td>
              <td>{{ stamp(r.first_seen, data.timezone) }}</td>
              <td>{{ stamp(r.last_seen, data.timezone) }}</td>
              <td><n-tag size="small" :type="r.state === 'active' ? 'warning' : r.state === 'resolved' ? 'success' : 'default'">{{ state(r.state) }}</n-tag></td>
              <td>{{ stamp(r.finished_at, data.timezone) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="empty">{{ activeOnly ? '暂无显示的未恢复异常' : '暂无异常历史' }}</div>
    </n-card>

    <n-card title="通知投递记录" class="panel">
      <div v-if="data.notifications.length" class="table-scroll capped">
        <table>
          <thead><tr><th>入队时间</th><th>通道</th><th>类型</th><th>状态</th><th>尝试</th><th>错误 / 下次重试</th></tr></thead>
          <tbody>
            <tr v-for="r in data.notifications" :key="r.id">
              <td>{{ stamp(r.created_at, data.timezone) }}</td>
              <td>{{ channelLabels[r.channel] || r.channel }}</td>
              <td>{{ noticeType(r) }}</td>
              <td><n-tag size="small" :type="r.status === 'accepted' ? 'success' : r.status === 'failed' ? 'error' : 'default'">{{ state(r.status) }}</n-tag></td>
              <td>{{ r.attempts }}</td>
              <td>{{ r.last_error ? errorLabel(r.last_error) : '—' }}<div v-if="r.status === 'pending'" class="muted small">{{ pendingLabel(r,data) }}</div></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="empty">暂无通知记录</div>
    </n-card>
  </template>
</template>

<style scoped>
.active-summary { margin: 12px 0; }
.active-summary a { color: inherit; }
.incident-group { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 12px; margin: 8px 0; }
#incident-log { scroll-margin-top: 65px; }
.monitor-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
.monitor-grid > div, .channel-grid article { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; min-width: 0; }
.monitor-grid span, .monitor-grid small { display: block; color: var(--muted); font-size: 12px; }
.monitor-grid strong { display: block; font-size: 22px; margin: 6px 0; overflow-wrap: anywhere; }
.monitor-grid .stamp { font-size: 16px; }
.channel-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.monitor-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
.check { display: flex; align-items: center; gap: 5px; font-size: 12px; }
.capped { max-height: 480px; }
.cfg-form { display: flex; flex-direction: column; gap: 12px; }
.toggle-row { display: flex; align-items: center; gap: 8px; font-weight: 500; font-size: 13px; }
.three-col { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field label { font-size: 13px; font-weight: 500; }
.num-input { height: 34px; padding: 0 10px; border-radius: 4px; border: 1px solid var(--border); background: var(--bg); color: inherit; }
.rules-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.rule-item { display: flex; align-items: center; gap: 6px; font-size: 13px; }
@media (max-width: 720px) { .monitor-grid, .channel-grid, .three-col, .rules-grid { grid-template-columns: 1fr; } }
</style>
