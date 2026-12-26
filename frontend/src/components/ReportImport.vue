<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, type Receipt, validTargets } from '../api'
import QualityTargets from './QualityTargets.vue'
import { rejectionHints } from '../publications'
import { fieldValue } from '../sections'
import ReportQuality from './ReportQuality.vue'
import { sessionTitle, type MarketSession } from '../marketSessions'

const props = defineProps<{ target?: {day:string;session:MarketSession} }>()

const goals = ref({min_completeness:0, min_verified:0})
function submit(action:'preview'|'import',report:unknown) {
  const targeted=!!(goals.value.min_completeness || goals.value.min_verified)
  return api<Receipt>('/reports/'+action+(targeted?'/targets':'')+targetQuery(),
    targeted?{...goals.value,report}:report)
}
function targetQuery() {
  const t=props.target
  return t?'?'+new URLSearchParams({backfill:t.day+'/'+t.session}):''
}
const busy = ref(false)
const error = ref('')
const receipt = ref<Receipt>()
const pending = shallowRef<unknown>()
const emit = defineEmits<{ saved:[r:Receipt] }>()
const status: Record<string,string> = { created:'新建', updated:'补更', duplicate:'重复，不新增版本' }
function statusText(code:string) {
  return status[code] || fieldValue('status', code) || code
}
const problems: Record<string,string> = {
  ...rejectionHints,
  quality_target_missed:'报告未达到本次投递目标，请核实缺少的内容与来源。',
  backfill_target_mismatch:'文件的交易日期或报告时段与所选目标不一致。',
  backfill_requires_first_version:'仅能补录首份正式报告，请核对最新归档状态。',
  schedule_slot_busy: '该时段已有待执行或运行中的预约。请等待完成，或先撤销未到期预约再补录。',
  test_migration_pending: '请先在「测试归档」确认该日历史版本迁移。',
  market_closed: '所选日期为休市日。', calendar_missing:'请先导入当日交易日历。',
  base_version_mismatch:'版本已变化，请核对最新报告后再提交。',
  validation_failed:'日报格式校验失败，请检查模块、来源、日期和测试标记。',
  stale_generation:'生成时间必须晚于上一版本。',
}
function reset() { error.value=''; receipt.value=undefined; pending.value=undefined }
async function preflight(event:Event) {
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]
  input.value=''
  if(!file)return
  reset()
  if(file.size>4*1024*1024){error.value='文件超过 4 MiB';return}
  busy.value=true
  try {
    const report=JSON.parse(await file.text())
    const result=await submit('preview',report)
    if(props.target && (result.is_test || result.trade_date!==props.target.day ||
        result.report_type!==props.target.session || (result.success && result.projected_status!=='created'))) {
      error.value='只能补入选定日期与时段的首份正式报告。请检查文件和当前归档状态。'
      return
    }
    receipt.value=result
    if(result.success) pending.value=report
    else error.value=problems[result.error_code||''] || result.error_code || '预检失败'
  } catch(e) {
    error.value=e instanceof SyntaxError ? '请检查日报 JSON 文件格式。' : e instanceof Error ? problems[e.message]||e.message : '预检失败'
  }
  finally { busy.value=false }
}
async function save() {
  if(!pending.value || busy.value) return
  busy.value=true
  try{
    const result=await submit('import',pending.value)
    pending.value=undefined
    receipt.value=result
    if(result.success) emit('saved',result)
    else error.value=problems[result.error_code||''] || result.error_code || '归档失败'
  } catch(e) { error.value=e instanceof Error ? problems[e.message]||e.message : '导入失败' }
  finally {busy.value=false}
}
</script>
<template>
  <QualityTargets v-model="goals" :busy="busy" @changed="reset"/>
  <p v-if="!validTargets(goals)" role="alert">请将两项目标填写为 0 至 100 的整数。</p>
  <div class="import-row"><label>日报 JSON · 先预检再导入 <input type="file" accept=".json,application/json" :disabled="busy || !validTargets(goals)" @change="preflight"></label></div>
  <n-alert v-if="error" type="error">{{ error }} <code v-if="receipt?.error_code && problems[receipt.error_code]" class="muted small">{{receipt.error_code}}</code></n-alert>
  <template v-if="receipt">
    <p><strong>{{receipt.is_test?'测试区':'正式区'}} · {{receipt.trade_date}} · {{sessionTitle(receipt.report_type)}}</strong>
      {{pending?'预检通过，尚未入库':receipt.success?'已处理':'未入库'}} ·
      <span :title="receipt.projected_status||receipt.status">{{statusText(receipt.projected_status||receipt.status)}}</span>
      <span v-if="receipt.version">V{{receipt.version}}</span></p>
    <ReportQuality :quality="receipt.quality"/>
    <div class="table-tools">
      <n-button v-if="pending" type="primary" size="small" :loading="busy" @click="save">{{target?'确认补入正式报告':receipt.is_test?'确认导入测试区':'确认导入正式区'}}</n-button>
      <n-button :disabled="busy" size="small" @click="reset">{{ pending?'取消':'关闭' }}</n-button>
    </div>
  </template>
</template>
