<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { downloadReport, sendReport, defaultTargets, type Receipt, validTargets } from '../api'
import {sessionGoals} from '../dotPublication'
import EvidenceSelection from './EvidenceSelection.vue'
import QualityTargets from './QualityTargets.vue'
import { rejectionHints } from '../publications'
import { fieldLabel, fieldValue, qualityLabels } from '../sections'
import ReportQuality from './ReportQuality.vue'
import { sessionTitle, type MarketSession } from '../marketSessions'
import { metrics, percentage, type ReportKey } from '../recheck'

type RevisionReceipt = Receipt & {repair?:{
  confirmation:string; previous_generated_at:string; generated_at:string; sources_changed:boolean
  previous_statistics:Pick<Receipt['quality']['statistics'],typeof metrics[number]>
  changes:Array<{
    section:string; content_changed:boolean; quality_changed:boolean; before_status:string; after_status:string
    fields?:string[]; quality_fields?:string[]; row_fields?:{row:number;fields:string[]}[]
    before_count?:number; after_count?:number; changed_count?:number; changed_rows?:number[]
  }>
}}
const props = defineProps<{ target?: {day:string;session:MarketSession}; revision?:ReportKey; batch?:boolean; templateCheck?:boolean }>()

const checklist=!!props.revision&&!!props.templateCheck
const goals = ref(props.revision&&checklist?sessionGoals(props.revision.report_type):defaultTargets())
const previewing=ref(false)
const strict=ref(true),automatic=ref(true)
function submit(action:'preview'|'import',report:string) {
  const r=props.revision
  if(r) {
    const body={...goals.value,...(checklist?{require_clean:true}:{}),trade_date:r.trade_date,report_type:r.report_type,version:r.version}
    if(action==='preview')return sendReport<RevisionReceipt>('/report-repairs/preview',report,body)
    return sendReport<RevisionReceipt>('/report-repairs/confirm',report,{...body,confirmation:receipt.value?.repair?.confirmation})
  }
  const targeted=strict.value||Object.values(goals.value).some(Boolean)
  return sendReport<RevisionReceipt>('/reports/'+action+(targeted?'/targets':'')+targetQuery(),
    report,targeted?{...goals.value,require_clean:strict.value}:undefined)
}
function targetQuery() {
  const t=props.target
  return t?'?'+new URLSearchParams({backfill:t.day+'/'+t.session}):''
}
const building=ref(false)
const busy = ref(false)
const error = ref('')
const receipt = ref<RevisionReceipt>()
const pending = shallowRef<string>()
const emit = defineEmits<{ saved:[r:Receipt] }>()
const status: Record<string,string> = { created:'新建', updated:'补更', duplicate:'重复，不新增版本' }
function statusText(code:string) {
  return status[code] || fieldValue('status', code) || code
}
const problems: Record<string,string> = {
  ...rejectionHints,
  quality_review_required:'严格检查拦截，未入库。请按下方字段和行号核对原始证据，修正后重新预检。',
  report_unreadable:'原版无法读取，请先核对备份。', version_not_found:'未找到该版本，请刷新历史目录。',
  repair_test_not_allowed:'测试报告不能作为正式修订稿。',
  repair_target_mismatch:'交易日、时段或基准版本不匹配，请从所选版本重新准备修订稿。',
  repair_preview_changed:'修订内容、质量目标或行情核对结果已变化，请重新预检。',
  repair_duplicate:'该内容已存在于历史版本中，无需重复归档。',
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
async function downloadBase() {
  const r=props.revision
  if(!r || busy.value)return
  reset()
  busy.value=true
  try {
    await downloadReport(r,true)
  } catch(e) { error.value=e instanceof Error ? problems[e.message]||e.message : '读取基准版本失败' }
  finally { busy.value=false }
}
async function preflight(event:Event) {
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]
  input.value=''
  if(!file)return
  reset()
  if(file.size>4*1024*1024){error.value='文件超过 4 MiB';return}
  busy.value=true
  try{await previewDraft(await file.text())}
  catch{error.value='无法读取日报文件'}
  finally{busy.value=false}
}
async function previewDraft(report:string) {
  reset()
  busy.value=true
  try {
    if(!props.revision&&automatic.value&&strict.value){
      const session=JSON.parse(report)?.report_type
      goals.value=sessionGoals(session==='pre_market'||session==='intraday'?session:'post_market')
    }
    const result=await submit('preview',report)
    if(props.target && (result.is_test || result.trade_date!==props.target.day ||
        result.report_type!==props.target.session || (result.success && result.projected_status!=='created'))) {
      error.value='只能补入选定日期与时段的首份正式报告。请检查文件和当前归档状态。'
      return
    }
    const r=props.revision
    if(r && result.success && (result.is_test || result.trade_date!==r.trade_date ||
        result.report_type!==r.report_type || result.version!==r.version+1 ||
        result.projected_status!=='updated' || !result.repair?.confirmation)) {
      error.value='无法确认本次修订的基准版本，请刷新复检目录。'
      return
    }
    if(checklist && result.success && !result.quality?.acceptance?.met){
      error.value='服务未确认严格验收，请核对部署版本并重新预检。'
      return
    }
    previewing.value=true
    receipt.value=result
    if(result.success) pending.value=report
    else error.value=problems[result.error_code||''] || result.error_code || '预检失败'
  } catch(e) {
    error.value=e instanceof SyntaxError ? '请检查日报 JSON 文件格式。' : e instanceof Error ? problems[e.message]||e.message : '预检失败'
  }
  finally { busy.value=false }
}
defineExpose({previewDraft})
async function save() {
  if(!pending.value || busy.value) return
  busy.value=true
  try{
    const result=await submit('import',pending.value)
    pending.value=undefined
    previewing.value=false
    receipt.value=result
    if(result.success) emit('saved',result)
    else error.value=problems[result.error_code||''] || result.error_code || '归档失败'
  } catch(e) {
    if(props.revision) reset()
    error.value=e instanceof Error ? problems[e.message]||e.message : '导入失败'
  }
  finally {busy.value=false}
}
</script>
<template>
  <template v-if="revision&&!batch">
    <p>正式归档 · {{revision.trade_date}} · {{sessionTitle(revision.report_type)}} · 基准 V{{revision.version}}</p>
    <EvidenceSelection @working="building=$event" :revision="revision" :busy="busy||!validTargets(goals)" @reset="reset" @draft="previewDraft"/>
    <n-button size="small" :disabled="busy" @click="downloadBase">下载此版修订底稿</n-button>
    <p class="muted small">底稿含原文和可能的持仓信息，请妥善保管。底稿和提交保留原始数字，编辑时请使用支持超长整数的工具。依据原始来源补全记录，保留交易日、时段和 base_version={{revision.version}}，更新 generated_at 为实际修订时间。请勿更改测试标记或降低已有核实状态。</p>
    <p>预检只展示差异。确认后将新增正式版本，保留原版，并按现有订阅发送通知。</p>
  </template>
  <p v-if="!revision&&!batch"><label><input type="checkbox" v-model="strict" :disabled="busy" @change="reset();if(automatic)goals=defaultTargets()"> 严格导入（推荐）</label>
    {{strict?'预检和写入均拦截警告及排除项。':'兼容导入仍检查已设质量目标，未核实行情可能无法用于统计。'}}</p>
  <label v-if="strict&&!revision&&!batch"><input type="checkbox" v-model="automatic" :disabled="busy" @change="reset();goals=defaultTargets()"> 预检时按稿件时段应用最低目标，手动修改目标后取消自动</label>
  <p v-if="checklist" class="muted small">严格修订 · 预检与确认均按该时段最低目标核对。行情与持仓需逐行明确交易日、核实状态及来源。存在警告、排除项或缺失证据时不会新增版本。</p>
  <p v-else-if="revision" class="muted small">常规历史修订 · 按已设置的目标核对。通过后仍可能有警告或缺少逐行证据，请核对明细。</p>
  <QualityTargets v-if="!batch" :locked="checklist" v-model="goals" :busy="busy||building" @changed="automatic=false;reset()"/>
  <p v-if="!validTargets(goals)" role="alert">请将各项目标填写为 0 至 100 的整数。</p>
  <div v-if="!batch" class="import-row"><label>日报 JSON · 先预检再导入 <input type="file" accept=".json,application/json" :disabled="busy || building || !validTargets(goals)" @change="preflight"></label></div>
  <n-alert v-if="error" type="error">{{ error }} <code v-if="receipt?.error_code && problems[receipt.error_code]" class="muted small">{{receipt.error_code}}</code></n-alert>
  <template v-if="receipt">
    <p><strong>{{receipt.is_test?'测试区':'正式区'}} · {{receipt.trade_date}} · {{sessionTitle(receipt.report_type)}}</strong>
      {{pending?'预检通过，尚未入库':receipt.success?'已处理':'未入库'}} ·
      <span :title="receipt.projected_status||receipt.status">{{statusText(receipt.projected_status||receipt.status)}}</span>
      <span v-if="receipt.version">V{{receipt.version}}</span></p>
    <div v-if="pending && receipt.repair">
      <strong>修订预览 · V{{revision?.version}} → V{{receipt.version}}</strong>
      <p>生成时间 {{receipt.repair.previous_generated_at}} → {{receipt.repair.generated_at}} · 数据来源{{receipt.repair.sources_changed?'有变动':'未变动'}}</p>
      <div v-for="key in metrics" :key="key">
        <template v-if="key!=='closes' || receipt.report_type==='post_market'">
          {{fieldLabel(key)}}可用率 · {{percentage(receipt.repair.previous_statistics[key])}} → {{percentage(receipt.quality.statistics[key])}}
          （{{receipt.repair.previous_statistics[key].usable}} / {{receipt.repair.previous_statistics[key].total}} → {{receipt.quality.statistics[key].usable}} / {{receipt.quality.statistics[key].total}}）
        </template>
      </div>
      <p class="muted small">按原始顺序对比，每个模块最多列出前 20 个变动行，每条最多列出 20 个变动字段。</p>
      <ul>
        <li v-for="item in receipt.repair.changes" :key="item.section">
          {{fieldLabel(item.section)}} · {{item.content_changed?'内容有变动':'内容未变动'}}
          <span v-if="item.quality_changed"> · 核实信息已变更（{{qualityLabels[item.before_status]}} → {{qualityLabels[item.after_status]}}）</span>
          <div v-if="item.fields?.length">变动字段 · {{item.fields.map(fieldLabel).join('、')}}</div>
          <div v-if="item.quality_fields?.length">核实字段 · {{item.quality_fields.map(fieldLabel).join('、')}}</div>
          <span v-if="item.changed_count"> · {{item.before_count}} → {{item.after_count}} 条，按顺序比较有 {{item.changed_count}} 行差异（行号 {{item.changed_rows?.join('、')}}{{item.changed_count>20?'…':''}}）</span>
          <template v-for="row in item.row_fields" :key="row.row">
            <div v-if="row.fields.length">第 {{row.row}} 行 · {{row.fields.map(fieldLabel).join('、')}}</div>
          </template>
        </li>
      </ul>
    </div>
    <p v-if="receipt.quality?.preflight?.evidence_missing" role="alert">
      逐行证据缺 {{receipt.quality.preflight.evidence_missing}} 项，涉及 {{receipt.quality.preflight.inherited_rows}} 行沿用已核实模块的依据。仅凭模块声明无法通过严格入库验收。
    </p>
    <ReportQuality v-if="receipt.quality" :quality="receipt.quality" :identity="{...receipt,preview:previewing,base_version:revision?.version}"/>
    <div class="table-tools">
      <n-button v-if="pending" type="primary" size="small" :loading="busy" @click="save">{{revision?'确认新增正式版 V'+receipt.version:target?'确认补入正式报告':receipt.is_test?'确认导入测试区':'确认导入正式区'}}</n-button>
      <n-button :disabled="busy" size="small" @click="reset">{{ pending?'取消':'关闭' }}</n-button>
    </div>
  </template>
</template>
