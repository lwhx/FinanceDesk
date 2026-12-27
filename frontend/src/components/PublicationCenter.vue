<script setup lang="ts">
import PublicationReview from './PublicationReview.vue'
import WindowPicker from './WindowPicker.vue'
import {windowDays} from '../publicationWindow'
import { nextTick, watch, computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { NAlert, NButton, NCard } from 'naive-ui'
import { api, ApiError } from '../api'
import CalendarWarnings from './CalendarWarnings.vue'
import PublicationPlans from './PublicationPlans.vue'
import DeliveryHistory from './DeliveryHistory.vue'
import { sessions, sessionTitle, type MarketSession } from '../marketSessions'
import { errorLabel, stamp, stateLabels } from '../monitor'
import {
  automaticTrend, publicationFailures, groupDays, gapKind, gapBreakdown, gapSummary, deliveryAdvice, subscriptionWarning, canBackfill, failedBatches, slotLabel, type GapFilter, submitLabels, deliveryLabels, rejectionHints,
  retryBlockReason, retryRequest, slotDetail, type PublicationData, type Slot,
} from '../publications'

const emit = defineEmits<{
  open: [day:string, version:number, session:MarketSession]
  backfill: [day:string, session:MarketSession]
  review: [day:string, version:number, session:MarketSession]
  notifications: []
  calendar: [year?:number]
  monitor: []
  migration: []
}>()
const data = shallowRef<PublicationData>()
const busy = ref(false)
const retrying = ref(false)
const error = ref('')
const message = ref('')
const retryError = ref('')
const gapFilter = ref<GapFilter>('')
const date = ref('')
const expanded = ref('')
const days = computed(()=>groupDays(data.value?.rows ?? [],gapFilter.value))
const selected = computed(()=>data.value?.rows.find(row=>slotKey(row)===expanded.value))
const gaps = computed(()=>gapSummary(data.value?.rows ?? []))
const totals = computed(()=>gapBreakdown(data.value?.rows ?? []))
const warning = computed(()=>data.value ? subscriptionWarning(data.value.serverchan_state,data.value.report_sessions) : '')
const trend = computed(()=>automaticTrend(data.value?.rows??[]))
const success = computed(()=>trend.value.reduce((a,[,d])=>({total:a.total+d.total,success:a.success+d.success}),{total:0,success:0}))
const counts = computed(()=>{
  const rows = data.value?.rows ?? []
  const failures = publicationFailures(rows)
  return [
    ['正式入库',rows.filter(r=>r.version).length],
    ['计划内缺报',totals.value.missing+' 个时段'],
    ['计划待核对',totals.value.unconfirmed],
    ['计划外空档',totals.value.outside],
    ['起始日前空档',totals.value.historical],
    ['日历未覆盖',new Set(rows.filter(r=>r.calendar==='unknown').map(r=>r.trade_date)).size+' 天'],
    ['最新版本推送失败',failures.failed],
    ['推送超时',failures.expired],
    ['未归档的预约失败',failures.appointments],
    ['其他未归档退回',failures.rejected],
    ['全部失败批次',rows.reduce((n,row)=>n+failedBatches(row),0)],
  ]
})
const last = computed(()=>data.value?.latest_mcp_submission)
const sourceLabels: Record<string,string> = { mcp:'MCP', manual:'网页导入', scheduled:'站内定时', unknown:'未知来源' }
const calendarLabels = {open:'交易日',closed:'休市',unknown:'日历未覆盖'}
const format = (ts?:number|null)=>stamp(ts ?? null,data.value?.timezone)
const slotKey = (row:Slot)=>row.trade_date+'-'+row.report_type
async function resolve(row:Slot){
  if(error.value||busy.value||retrying.value||!data.value?.rows.includes(row))return
  if(row.migration_pending)return emit('migration')
  if(row.version)return emit('review',row.trade_date,row.version,row.report_type)
  if(row.schedule){
    gapFilter.value=''
    expanded.value=slotKey(row)
    await nextTick()
    document.getElementById('trace-'+slotKey(row))?.scrollIntoView({block:'center'})
  }else if(canBackfill(row)&&gapKind(row)==='missing')emit('backfill',row.trade_date,row.report_type)
}
function toggle(row:Slot) {
  if (retrying.value) return
  expanded.value = expanded.value===slotKey(row) ? '' : slotKey(row)
  message.value = retryError.value = ''
}

let timer: ReturnType<typeof setTimeout> | undefined
let request = 0
let disposed = false
let endDate = ''
function schedule() {
  clearTimeout(timer)
  if (disposed || document.hidden) return
  timer = setTimeout(()=>{ if (!document.hidden) void refresh() },30000)
}
async function refresh() {
  if (disposed) return
  clearTimeout(timer)
  const id = ++request
  busy.value = true
  const query = new URLSearchParams({days:String(windowDays.value), diagnostics:'true'})
  if (endDate) query.set('end_date',endDate)
  try {
    const result = await api<PublicationData>('/publications?'+query)
    if (disposed || id!==request) return
    if (!date.value || (!endDate && date.value===data.value?.today)) date.value = result.end_date
    data.value = result
    error.value = ''
    if (expanded.value && !selected.value) expanded.value = ''
  } catch {
    if (!disposed && id===request)
      error.value = data.value ? '刷新失败，仍显示上次查询结果。请刷新后再操作。' : '读取发布记录失败，请检查服务状态并重试。'
  } finally {
    if (!disposed && id===request) {
      busy.value = false
      schedule()
    }
  }
}
function changeRange(day:string) {
  if (retrying.value) return
  date.value = endDate = day
  data.value = undefined
  expanded.value = message.value = retryError.value = error.value = ''
  void refresh()
}
watch(windowDays,()=>changeRange(endDate||''))
function visibility() {
  if (document.hidden) clearTimeout(timer)
  else if (!retrying.value && !busy.value) void refresh()
}
onMounted(()=>{
  document.addEventListener('visibilitychange',visibility)
  visibility()
})
onBeforeUnmount(()=>{
  disposed = true
  request++
  clearTimeout(timer)
  document.removeEventListener('visibilitychange',visibility)
})
defineExpose({ refresh })

async function retry(row:Slot) {
  const requestBody = retryRequest(row)
  if (!requestBody || retrying.value || busy.value || error.value || selected.value!==row) return
  const report = row.trade_date+' '+sessionTitle(row.report_type)+' V'+row.version
  if (!window.confirm('确认向 Server酱 补发 '+report+' 的通知？将占用通道请求额度，可能重复送达。报告内容和归档版本不会改变。')) return
  clearTimeout(timer)
  message.value = retryError.value = ''
  retrying.value = true
  try {
    const result = await api<{status:string;id:number}>('/publications/retry', requestBody)
    if (result.status!=='queued') throw new Error()
    message.value = report+' 的补发任务已入队，编号 '+result.id+'。请查看更新后的推送状态。'
  } catch(e) {
    if (e instanceof ApiError && e.detail==='retry_unavailable') retryError.value = '该通知已不能补发，请检查最新状态。'
    else if (e instanceof ApiError && ['settings_changed','notification_daily_limit','notification_worker_unavailable'].includes(e.detail))
      retryError.value = errorLabel(e.detail)
    else retryError.value = '无法确认补发结果。请先核对投递记录，避免重复发送。'
  } finally {
    await refresh()
    retrying.value = false
  }
}
</script>

<template>
  <n-card class="panel center" size="small" :title="windowDays+' 天发布概览'">
    <template #header-extra>
      <n-button size="small" :loading="busy" :disabled="retrying" @click="refresh()">刷新记录</n-button>
    </template>
    <WindowPicker :disabled="busy||retrying"/>
    <form class="line" @submit.prevent="changeRange(date)">
      <label>截至日期 <input type="date" v-model="date" class="archive-date" min="1990-01-01" :max="data?.today" /></label>
      <n-button size="small" attr-type="submit" :disabled="retrying">查询</n-button>
      <n-button size="small" :disabled="retrying" @click="changeRange('')">截至今天</n-button>
      <label>日期筛选
        <select v-model="gapFilter" class="archive-date" :disabled="retrying">
          <option value="">全部日期</option>
          <option value="missing">只看计划内缺报日</option>
          <option value="unconfirmed">计划待核对</option>
          <option value="planned">计划内缺报及待核对</option>
          <option value="outside">计划外空档</option>
          <option value="historical">起始日前空档</option>
        </select>
      </label>
    </form>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <p v-if="!data && busy" role="status">正在读取发布记录…</p>
    <template v-if="data">
      <p class="muted small">{{data.start_date}} 至 {{data.end_date}} · {{data.timezone}} · {{format(data.now)}} 更新 · 页面可见时每 30 秒刷新</p>
      <div class="numbers">
        <div v-for="[name,value] in counts" :key="name"><small class="muted">{{name}}</small><strong>{{value}}</strong></div>
      </div>
      <section class="actions" v-if="gaps.count || totals.unconfirmed || gaps.outsidePlan.length">
        <p v-if="gaps.count">
          <strong>缺报涉及 {{gaps.days}} 个交易日</strong>
          <span v-for="s in sessions" :key="s.id"> · {{s.title}} {{gaps.bySession[s.id]}} 份</span>
        </p>
        <p v-if="gaps.outsidePlan.length">所选期间内存在计划外空档且当前仍启用缺报检查的时段包括 {{gaps.outsidePlan.map(sessionTitle).join('、')}}。</p>
        <p v-if="data.plans_revision==='initial' && totals.unconfirmed">当前按入库与当日记录推断，待核对时段不计入缺报。可在「快速设置计划」填写实际起始日并选择投递时段。</p>
      </section>
      <n-alert v-if="gaps.migrationDays.length" type="warning" class="migration" title="历史测试稿阻止对应日期的盘后正式稿入库">
        {{gaps.migrationDays.join('、')}} · 请先备份并核对版本。迁移后请核对保留的正式版本。缺报时可补录，已有正式稿需修订时请基于最新版本提交。
        <n-button size="tiny" @click="emit('migration')">查看迁移预览</n-button>
      </n-alert>
      <PublicationReview v-if="data.plans" :data="data" :disabled="busy||retrying||!!error"
        @resolve="resolve" @refresh="refresh()" @monitor="emit('monitor')"/>
      <PublicationPlans v-if="data.plans" :data="data" :revision="data.plans_revision"
        :disabled="busy || retrying || !!error" @saved="refresh()" @open="(day,version,session)=>emit('open',day,version,session)" @monitor="emit('monitor')" @notifications="emit('notifications')" />
      <details class="panel">
        <summary>自动发布成功率 · {{success.total ? (100*success.success/success.total).toFixed(1)+'% （'+success.success+'/'+success.total+'）':'暂无样本'}}</summary>
        <p class="small">统计所选范围内计划内已归档和超期的开市时段，排除计划待核对项。有 MCP 或预约新建、修订成功记录的时段计入分子。重复投递和手动补报不计自动成功。</p>
        <div v-for="[date,d] in trend" :key="date" class="small">
          {{date}}　<progress :max="d.total" :value="d.success"/>　{{d.success}} / {{d.total}}　其他归档 {{d.manual}}　缺报 {{d.total-d.success-d.manual}}
        </div>
      </details>
      <div class="summary">
        <section>
          <strong>全站正式 MCP 投递</strong>
          <p>最近提交 {{format(data.latest_mcp_at)}}</p>
          <p v-if="last" class="small">{{last.trade_date==='unknown'?'日期未知':last.trade_date}} · {{sessionTitle(last.report_type)}} · {{submitLabels[last.status]}}
            <span v-if="last.error_code"> · {{last.error_code}} {{rejectionHints[last.error_code]}}</span>
          </p>
          <p>最近新版本入库 {{format(data.latest_mcp_archive_at)}}</p>
        </section>
        <section>
          <strong>Server酱 · {{stateLabels[data.serverchan_state] || data.serverchan_state}}</strong>
          <p>今日请求 {{data.attempts_today}} / {{data.daily_limit}} · {{format(data.resets_at)}} 重置</p>
          <p v-if="data.report_sessions.length" class="small">当前订阅 {{data.report_sessions.map(sessionTitle).join('、')}} · {{data.report_updates?'含修订版':'仅首版'}}</p>
          <n-alert v-if="warning" type="warning" :show-icon="false">{{warning}}</n-alert>
          <div class="line settings">
            <n-button v-if="!data.plans" size="small" :disabled="retrying" @click="emit('notifications')">设置报告订阅</n-button>
            <span class="small muted">保存后对新归档生效，历史报告不会自动补发。</span>
          </div>
          <p v-if="data.attempts_today>=data.daily_limit" class="warn">本地额度已用完，重置后才可继续请求。</p>
        </section>
      </div>
      <CalendarWarnings :future="data.future_missing" :boundary="data.year_boundary" @calendar="year=>emit('calendar',year)" />
      <p class="muted small">选择时段查看预约、提交、入库和各版本通知。超期空档中，未启用的时段列为计划外，启用前的日期列为起始日前空档。告警开关不改变统计，时间表不代表外部任务已执行。</p>
      <div v-if="!days.length" class="empty">{{gapFilter?'当前范围内没有符合筛选条件的日期。':'当前范围内暂无记录。'}}</div>
      <div v-else class="calendar-grid">
        <div class="grid columns">
          <span>报告日期</span>
          <strong v-for="s in sessions" :key="s.id">{{s.title}}</strong>
        </div>
        <article v-for="{day,slots} in days" :key="day">
          <div class="grid">
            <div class="day"><strong>{{day}}</strong><span class="muted small">{{calendarLabels[slots[0].calendar]}}</span></div>
            <button v-for="slot in slots" :key="slot.report_type" type="button" class="slot"
              :aria-expanded="slotKey(slot)===expanded"
              :aria-label="[day,sessionTitle(slot.report_type),slotLabel(slot),slot.version ? 'V'+slot.version : '',slotDetail(slot),slot.schedule?'已预约 '+format(slot.schedule.run_at):'',slot.migration_pending?'待迁移':''].join(' ')"
              :class="{overdue:gapKind(slot)==='missing',archived:!!slot.version,issue:slot.state==='calendar_unknown'||slot.state==='rejected'}"
              @click="toggle(slot)">
              <small class="part">{{sessionTitle(slot.report_type)}}</small>
              <strong>{{slotLabel(slot)}}<template v-if="slot.version"> V{{slot.version}}</template></strong>
              <small v-if="slot.schedule">{{slot.schedule.status==='running'?'执行中':slot.schedule.retry_at?'待重试':'已预约'}} · {{format(slot.schedule.retry_at??slot.schedule.run_at)}}</small>
              <small v-if="slot.schedule_failed && !slot.version" class="warn">曾有预约失败</small>
              <small v-if="slot.migration_pending" class="warn">测试稿待迁移</small>
              <small v-if="slotDetail(slot)" :class="{warn:slot.delivery?.status==='failed'||slot.delivery?.last_error==='queue_expired'}">{{slotDetail(slot)}}</small>
              <small v-if="failedBatches(slot) && slot.delivery?.status!=='failed'" class="warn">曾失败 {{failedBatches(slot)}} 批</small>
            </button>
          </div>
          <section class="trace" v-if="selected && selected.trade_date===day" :id="'trace-'+slotKey(selected)">
            <div class="line">
              <strong>{{day}} · {{sessionTitle(selected.report_type)}}</strong>
              <n-button v-if="selected.version" size="small" @click="emit('open',day,selected.version,selected.report_type)">查看 V{{selected.version}}</n-button>
              <n-button v-else-if="canBackfill(selected)" size="small" type="primary" :disabled="!!error || busy" @click="emit('backfill',day,selected.report_type)">补录报告</n-button>
              <n-button size="small" :disabled="retrying" @click="toggle(selected)">收起</n-button>
            </div>
            <n-alert v-if="selected.schedule" type="warning">
              预约 #{{selected.schedule.id}} · {{selected.schedule.status==='running'?'正在执行':'等待执行'}} · 预约时间 {{format(selected.schedule.run_at)}}。
              <span v-if="selected.schedule.retry_at">预计重试 {{format(selected.schedule.retry_at)}}。</span>
              <span v-if="!selected.version">为避免版本冲突，补录已暂停。请等待任务结束，或先在下方撤销未到期预约。</span>
            </n-alert>
            <n-alert v-if="selected.migration_pending" type="warning">该日有历史测试稿待迁移。请先到「测试归档」核对并处理，再提交盘后正式报告。</n-alert>
            <div class="stages">
              <section>
                <h4>计划与截止</h4>
                <p v-if="selected.in_plan!==false">预期 {{selected.planned}}（北京）</p>
                <p v-else>未纳入当前计划</p>
                <p>截止 {{selected.deadline}}（站点）</p>
                <p class="small">{{selected.monitor_enabled?'缺报告警已启用':'缺报告警未启用'}}</p>
                <p v-if="selected.schedule_failed" class="warn">此时段曾有站内预约失败，请核对预约记录。</p>
                <p v-if="selected.calendar==='unknown'">请先补全交易日历。</p>
              </section>
              <section>
                <h4>最近正式提交</h4>
                <template v-if="selected.submission">
                  <p>{{sourceLabels[selected.submission.source] || '其他'}} · {{submitLabels[selected.submission.status]}}</p>
                  <p>{{format(selected.submission.at)}}</p>
                  <p v-if="selected.submission.status==='duplicate'">内容与 V{{selected.submission.version}} 相同，不新增版本或推送。</p>
                  <p v-if="selected.submission.error_code" class="warn">{{selected.submission.error_code}} {{rejectionHints[selected.submission.error_code]}}</p>
                </template>
                <p v-else>未见正式提交记录</p>
                <p v-if="selected.last_test_at" class="small">最近测试 {{format(selected.last_test_at)}}，不计入正式归档。</p>
              </section>
              <section>
                <h4>正式归档</h4>
                <template v-if="selected.version">
                  <p>最新 V{{selected.version}}</p>
                  <p>{{format(selected.archived_at)}}</p>
                </template>
                <p v-else-if="selected.migration_pending">待处理历史测试稿</p>
                <p v-else-if="selected.schedule">已有预约，尚未归档</p>
                <p v-else>{{gapKind(selected)==='missing'?'已超期，等待补录':slotLabel(selected)}}</p>
              </section>
              <section>
                <h4>Server酱 <template v-if="selected.version">· V{{selected.version}}</template></h4>
                <template v-if="selected.delivery">
                  <p>{{deliveryLabels[selected.delivery.status] || '状态未知'}}</p>
                  <p v-if="selected.delivery.id && selected.delivery.created_at">入队 {{format(selected.delivery.created_at)}}</p>
                  <p v-if="selected.delivery.retry_blocked" class="warn">{{retryBlockReason(selected.delivery.retry_blocked)}}</p>
                  <p v-else-if="selected.delivery.status!=='pending'" class="small">{{deliveryAdvice(selected.delivery.status)}}</p>
                  <n-button v-if="selected.delivery.retry_blocked==='worker_unavailable'"
                    size="small" @click="emit('monitor')">检查后台服务</n-button>
                  <n-button v-else-if="['disabled','no_key','updates_disabled','unsubscribed'].includes(selected.delivery.retry_blocked || selected.delivery.status)"
                    size="small" :disabled="retrying" @click="emit('notifications')">核对当前订阅</n-button>
                  <p v-if="selected.delivery.id && selected.delivery.attempts!=null">本批次请求 {{selected.delivery.attempts}} 次，自动重试 {{Math.max(0,selected.delivery.attempts-1)}} 次</p>
                  <p v-if="selected.delivery.manual_retries">此版本已手动补发 {{selected.delivery.manual_retries}} 次，累计请求 {{selected.delivery.total_requests}} 次</p>
                  <p v-if="selected.delivery.finished_at">结束 {{format(selected.delivery.finished_at)}}</p>
                  <p v-if="selected.delivery.last_error" class="warn">{{errorLabel(selected.delivery.last_error)}}</p>
                  <p v-if="selected.delivery.status==='pending' && selected.delivery.next_attempt">下次尝试不早于 {{format(selected.delivery.next_attempt)}}</p>
                  <p v-else-if="selected.delivery.status==='pending'" class="warn">有效期内没有可用的重试时间。</p>
                  <p v-if="retryRequest(selected) && data.attempts_today>=data.daily_limit" class="warn">今日额度已用完，补发会先排队，最早在 {{format(data.resets_at)}} 重置后尝试发送。</p>
                  <n-button v-if="retryRequest(selected)" size="small" :loading="retrying" :disabled="!!error || busy" @click="retry(selected)">补发通知</n-button>
                  <n-button v-else-if="selected.delivery.retry_blocked" disabled size="small">补发通知</n-button>
                </template>
                <p v-else>{{selected.version?'没有该版本的推送记录':'无正式归档，不触发报告通知。'}}</p>
              </section>
            </div>
            <DeliveryHistory v-if="selected.delivery_history?.length" :events="selected.delivery_history" :timezone="data.timezone"
              @open="v=>selected && emit('open',day,v,selected.report_type)" />
            <n-alert v-if="message" type="success">{{message}}</n-alert>
            <n-alert v-if="retryError" type="error">{{retryError}}</n-alert>
          </section>
        </article>
      </div>
    </template>
  </n-card>
</template>

<style scoped>
.center{font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.actions,.migration,.settings{margin:10px 0}
.actions{border-left:3px solid var(--accent);padding-left:12px}
.center p,.center h4{margin:5px 0}
.line,.line label{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.line label{gap:5px;min-width:0}
.line input[type=date],.line select{max-width:100%}
.numbers,.summary,.stages,.grid{display:grid;gap:8px;grid-template-columns:repeat(4,minmax(0,1fr))}
.numbers{margin:14px 0;grid-template-columns:repeat(auto-fit,minmax(130px,1fr))}
.numbers>div{background:var(--bg);border-radius:8px;padding:10px 14px}
.numbers strong{display:block;font-size:21px}
.summary{grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin-bottom:12px}
.summary section{border-left:3px solid var(--accent);padding-left:12px}
.warn{color:#a44826}
.grid{grid-template-columns:minmax(112px,0.75fr) repeat(3,minmax(0,1fr));margin:6px 0}
.columns{text-align:center;padding:8px 0;color:var(--muted)}
.columns span{text-align:left}
.day,.slot{display:flex;align-items:center;justify-content:center;gap:4px 10px;flex-wrap:wrap}
.day{justify-content:flex-start;align-content:center}
.slot{border-radius:7px;color:var(--muted);background:var(--bg);padding:6px;border:1px solid transparent;min-height:44px}
.slot strong{font-weight:550}
.part{display:none}
.slot.archived{background:color-mix(in srgb,var(--accent) 10%,var(--panel));color:var(--accent)}
.slot.issue,.slot.overdue{background:color-mix(in srgb,#eb8735 10%,var(--panel));color:#945116}
.slot.overdue{color:#ad352c}
.dark .slot.overdue,.dark .warn{color:#ffa598}
.dark .slot.issue{color:#ffc285}
.slot:hover,.slot[aria-expanded=true]{border-color:var(--accent)}
.slot[aria-expanded=true]{box-shadow:inset 0 0 0 1px var(--accent)}
.trace{padding:14px;border:1px solid var(--border);border-radius:8px;margin-bottom:12px}
.trace .line>strong{margin-right:auto}
.stages{margin-top:12px;gap:14px}
.stages section{border-top:2px solid var(--border);padding-top:4px;font-size:13px}
.stages p{color:var(--muted)}
.stages p.warn{color:#ac4a33}
.dark .stages p.warn{color:#ffa598}
@media(max-width:1080px){.stages{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:680px){
  .summary,.stages{grid-template-columns:minmax(0,1fr);gap:10px}
  .numbers{grid-template-columns:repeat(2,minmax(0,1fr))}
  .grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:4px}
  .day{grid-column:1/-1;margin:5px 0}
  .columns{display:none}
  .part{display:block}
  .slot{font-size:13px;padding:6px 2px;flex-direction:column}
  .slot small{font-size:12px}
  .line label:first-child{width:100%}
  .trace{padding:10px}
}
</style>
