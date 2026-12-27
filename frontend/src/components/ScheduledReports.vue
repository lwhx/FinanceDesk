<script setup lang="ts">
import { stamp as siteStamp } from '../time'
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { NAlert, NButton, NCard } from 'naive-ui'
import DotPublication from './DotPublication.vue'
import {sessionGoals} from '../dotPublication'
import QualityTargets from './QualityTargets.vue'
import { api, sendReport, defaultTargets, ApiError, validTargets, type Receipt, type PublicationTargets } from '../api'
import { sessionTitle, type MarketSession } from '../marketSessions'
import ReportQuality from './ReportQuality.vue'

interface Job {
  id:number; status:string; trade_date:string; report_type:MarketSession; run_at:number
  attempts:number; next_attempt:number; finished_at:number|null; result:string|null
  last_error:string|null; version:number|null
}
type List = { timezone:string; items:Job[]; more:boolean; now:number }
type Draft = PublicationTargets & { require_clean:boolean; timezone:string; run_at:string }
type Preview = Receipt & { run_at:number; confirmation:string; timezone:string }
const emit = defineEmits<{ changed:[] }>()
const path = '/scheduled-reports'
const result = shallowRef<List>()
const page = ref(0)
const busy = ref(false)
const strict = ref(true)
const goals = ref(defaultTargets())
const automatic=ref(true)
const loading = ref(false)
const file = shallowRef<File>()
const runAt = ref('')
const error = ref('')
const listError = ref('')
const notice = ref('')
const review = shallowRef<{draft:Draft; receipt:Preview; raw:string}>()
const labels:Record<string,string> = {
  pending:'等待发布', running:'处理中', completed:'已归档', failed:'未发布', cancelled:'已撤销',
  duplicate:'内容已存在，沿用原版本', created:'新建', updated:'修订',
}
const errors:Record<string,string> = {
  quality_review_required:'严格预检未通过，请逐行核实警告和排除项。',
  quality_target_missed:'未达到已设定的质量目标，请核对模块和来源。',
  invalid_schedule_time:'时间不存在或有时区歧义，请另选时间。',
  schedule_out_of_range:'请使用站点时区，选择未来 7 天内的时间。',
  schedule_before_generation:'不能在报告生成时间之前发布。',
  schedule_test_not_allowed:'测试报告请使用测试归档。',
  schedule_slot_busy:'同一交易日和时段已有待处理任务。',
  schedule_duplicate:'相同内容已归档，无需安排。',
  schedule_timezone_changed:'站点时区已变更，请刷新后重新选择时间。',
  schedule_preview_changed:'报告、时间或任务状态有变，请重新预检。',
  schedule_not_cancellable:'已到执行时间或任务已处理，请刷新状态。',
  schedule_draft_invalid:'暂存稿件无法读取，请核对主密钥后重新提交。',
  restored_queue:'恢复备份时已取消，请重新核对稿件和时间。',
  schedule_expired:'已超过预约当天，停止补跑。',
  schedule_attempts_exhausted:'已达到最大尝试次数，请核对归档记录。',
  schedule_publish_failed:'执行失败，请检查报告和服务状态。',
  test_migration_pending:'请先确认历史测试记录迁移。',
  calendar_missing:'请先补齐对应交易日历。', market_closed:'该交易日为休市日。',
  stale_generation:'报告生成时间必须晚于上一版本。',
  base_version_mismatch:'基础版本已变化，请核对最新归档。',
  verified_section_downgrade:'不能降级已核实模块。', partial_section_downgrade:'不能降级部分核实模块。',
  database_unavailable:'数据库暂不可用。', validation_failed:'报告格式有误，请核对日期、模块和来源。',
  payload_too_large:'请求体超过 4 MiB，请精简稿件。',
}
function message(e: unknown) {
  if (e instanceof SyntaxError) return '请检查 JSON 文件格式。'
  return e instanceof ApiError ? errors[e.detail] || e.detail : '请求失败，请刷新状态后重试。'
}
function stamp(t:number, zone = result.value?.timezone) {
  return siteStamp(t,zone)
}
let timer:number|undefined
let sequence=0
async function refresh(target = page.value) {
  const id=++sequence
  loading.value=true
  try {
    const data=await api<List>(path+'?offset='+target*20)
    if (id!==sequence) return
    const last=result.value
    if (last && last.timezone!==data.timezone) { review.value=undefined; runAt.value='' }
    result.value=data
    page.value=target
    listError.value=''
    if (last?.items.some(a=>['running','pending'].includes(a.status) &&
        data.items.find(b=>a.id===b.id)?.status!==a.status)) emit('changed')
  } catch (e) { if(id===sequence) listError.value=message(e) }
  finally { if(id===sequence) loading.value=false }
}
onMounted(()=>{
  void refresh()
  timer=window.setInterval(()=>{
    if (!document.hidden && !busy.value && !loading.value && result.value?.items.some(
      j=>['pending','running'].includes(j.status))) void refresh()
  },15000)
})
onBeforeUnmount(()=>{ sequence++; window.clearInterval(timer) })
function invalidate() { review.value=undefined; error.value=''; notice.value='' }
function pick(ev:Event) {
  const input=ev.target as HTMLInputElement
  const chosen=input.files?.[0]
  input.value=''
  if (!chosen) return
  invalidate()
  file.value=undefined
  if(chosen.size>4*1024*1024) error.value=errors.payload_too_large
  else file.value=chosen
}
async function preview() {
  if(!result.value || busy.value || !file.value || !runAt.value) return
  invalidate()
  busy.value=true
  try {
    const raw=await file.value.text()
    if(automatic.value){
      const session=JSON.parse(raw)?.report_type
      goals.value=sessionGoals(session==='pre_market'||session==='intraday'?session:'post_market')
    }
    const draft:Draft={...goals.value,require_clean:strict.value,timezone:result.value.timezone,run_at:runAt.value}
    const receipt=await sendReport<Preview>(path+'/preview',raw,draft)
    if (!receipt.success) error.value=errors[receipt.error_code||''] || '预约预检未通过'
    review.value={draft,receipt,raw}
  } catch(e) { error.value=message(e) }
  finally { busy.value=false }
}
async function schedule() {
  if(!review.value?.receipt.success || busy.value) return
  busy.value=true
  error.value=''
  try {
    const job=await sendReport<Job>(path,review.value.raw,{...review.value.draft, confirmation:review.value.receipt.confirmation})
    file.value=undefined
    runAt.value=''
    notice.value='已安排任务 #'+job.id+'。到期前可撤销。'
    emit('changed')
    await refresh(0)
  } catch(e) { error.value=message(e) }
  finally { review.value=undefined; busy.value=false }
}
async function cancel(job:Job) {
  if(busy.value || !window.confirm('撤销 '+job.trade_date+' '+sessionTitle(job.report_type)+' 的预约并清除暂存稿件？')) return
  busy.value=true
  error.value=''
  notice.value=''
  try {
    await api(path+'/'+job.id+'/cancel',{})
    notice.value='已撤销任务 #'+job.id+'。'
    emit('changed')
  } catch(e) { error.value=message(e) }
  finally { await refresh(); busy.value=false }
}
</script>

<template>
  <n-card class="panel scheduled" title="已备稿定时发布" size="small">
    <template #header-extra><n-button size="small" :loading="loading" :disabled="busy" @click="refresh()">刷新任务</n-button></template>
    <p class="muted small">仅发布你确认的单份正式报告。稿件交易日不得晚于北京时间今天。系统不会采集行情或生成报告。服务重启后仅在预约当天补跑，归档通知沿用现有订阅。</p>
    <DotPublication/>
    <n-alert v-if="listError" type="error">{{ listError }}</n-alert>
    <template v-if="result">
      <label><input type="checkbox" v-model="strict" :disabled="busy" @change="invalidate"> 严格预检（推荐）</label>
      <p class="small muted">预览、确认和到期执行均检查同一份稿件及质量门槛。严格模式需要来源及非空市场结论或 AI 正文，遇到警告或排除项时停止发布。关闭后仍会核对已设门槛。</p>
      <label><input type="checkbox" :disabled="busy" v-model="automatic" @change="invalidate"> 按稿件时段自动选用最低目标（预检时应用，手动调整后取消自动）</label>
      <QualityTargets v-model="goals" :busy="busy" @changed="automatic=false;invalidate()"/>
      <p v-if="!validTargets(goals)" role="alert">请将各项目标填写为 0 至 100 的整数。</p>
      <div class="line">
        <label>发布时间（{{ result.timezone }}，未来 7 天内）
          <input v-model="runAt" type="datetime-local" :disabled="busy" @input="invalidate">
        </label>
        <label>正式报告 JSON
          <input type="file" accept=".json,application/json" :disabled="busy" @change="pick">
        </label>
        <n-button size="small" :disabled="busy || !runAt || !file || !validTargets(goals)" @click="preview">预检预约</n-button>
      </div>
      <p v-if="file" class="small">{{file.name}}</p>
      <n-alert v-if="error" type="error">{{error}}</n-alert>
      <n-alert v-if="notice" type="success">{{notice}}</n-alert>
      <section v-if="review" class="review">
        <strong v-if="review.receipt.success">{{review.receipt.trade_date}} · {{sessionTitle(review.receipt.report_type)}} · 预计{{labels[review.receipt.projected_status || '']}} V{{review.receipt.version}}</strong>
        <p v-if="review.receipt.success">将于 {{stamp(review.receipt.run_at,review.receipt.timezone)}}（{{review.receipt.timezone}}）尝试正式归档。到时重新检查交易日和版本，冲突时停止。</p>
        <ReportQuality :quality="review.receipt.quality" :identity="{...review.receipt,preview:true}"/>
        <div class="line">
          <n-button v-if="review.receipt.success" size="small" type="primary" :loading="busy" @click="schedule">确认定时发布</n-button>
          <n-button size="small" :disabled="busy" @click="invalidate">取消预检</n-button>
        </div>
      </section>
      <p class="muted small">任务记录 · {{result.timezone}} · 归档结果与通知受理状态分开记录</p>
      <p v-if="!result.items.length" class="muted">暂无定时发布任务</p>
      <article v-for="job in result.items" :key="job.id">
        <div class="line">
          <strong>#{{job.id}} · {{job.trade_date}} {{sessionTitle(job.report_type)}}</strong>
          <span>{{labels[job.status]}} {{job.version?'V'+job.version:''}}</span>
          <span v-if="job.result==='duplicate'">{{labels.duplicate}}</span>
          <n-button v-if="job.status==='pending' && job.run_at>result.now" size="tiny" :disabled="busy" @click="cancel(job)">撤销预约</n-button>
        </div>
        <div class="muted small">
          计划 {{stamp(job.run_at)}} · 已尝试 {{job.attempts}} 次
          <span v-if="job.finished_at"> · 结束 {{stamp(job.finished_at)}}</span>
          <span v-else-if="job.status==='pending' && job.attempts"> · 下次重试 {{stamp(job.next_attempt)}}</span>
          <span v-if="job.last_error"> · {{errors[job.last_error] || job.last_error}}</span>
        </div>
      </article>
      <div v-if="page||result.more" class="line">
        <n-button size="tiny" :disabled="busy||loading||!page" @click="refresh(page-1)">上一页</n-button>
        第 {{page+1}} 页
        <n-button size="tiny" :disabled="busy||loading||!result.more" @click="refresh(page+1)">下一页</n-button>
      </div>
    </template>
  </n-card>
</template>
<style scoped>
.scheduled { overflow-wrap:anywhere; min-width:0 }
.line { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin:6px 0 }
label { display:grid; gap:4px; min-width:0; max-width:100%; font-size:13px }
input { font:inherit; min-width:0; max-width:100%; box-sizing:border-box; color:inherit }
input[type="datetime-local"] { border:1px solid var(--border); border-radius:6px; background:var(--bg); padding:6px }
article,.review { padding:10px 0; border-top:1px solid var(--border) }
:deep(.n-card-header) { flex-wrap:wrap; gap:6px }
</style>
