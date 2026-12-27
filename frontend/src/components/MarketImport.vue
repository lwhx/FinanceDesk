<script setup lang="ts">
import { onMounted,ref } from 'vue'
import { NCard,NButton,NAlert } from 'naive-ui'
import CalendarBatch from './CalendarBatch.vue'
import { stamp } from '../time'
import { quoteLabels } from '../marketRepair'
import { api } from '../api'
type Coverage={count:number;last_day:string|null}
type Preview={provider:string;tool:string;acquired_at:string;prices?:Array<{market:string;code:string;trade_date:string;close:string}>;calendar?:{start_date:string;end_date:string;open_dates:string[]}}
type Conflict={market:string;code:string;trade_date:string;fields:string[];source:'report'|'supplement'}
type Result={price_conflict_count:number;price_conflicts:Conflict[];status:string;confirmation?:string;calendar_added:number;calendar_conflicts:string[];prices_added:number;prices_enriched:number;prices_unchanged:number}
defineProps<{initialYear?:number}>()
const emit=defineEmits<{changed:[]}>()
const coverage=ref<{calendar:Coverage;prices:Coverage}>(),result=ref<Result>()
const error=ref(''),busy=ref(false)
const input=ref<Preview>()
const messages:Record<string,string>={market_preview_changed:'行情或日历在预览后发生变化，未写入。请重新选择文件核对。',calendar_missing:'请先补全交易日历。',market_closed:'日线包含已标记休市的日期。',price_conflict:'与盘后归档或补充行情冲突，整批未写入。',validation_failed:'请核对来源、完整日历范围、采集时间与未复权价格。'}
async function load(){try{coverage.value=await api('/market/status')}catch{error.value='无法加载同步状态'}}
async function submit(save:boolean){
  if(!input.value||busy.value)return
  const confirmation=save ? result.value?.confirmation : undefined
  if(save&&!confirmation){error.value='请重新预览补全文件，核对服务版本后再确认。';return}
  busy.value=true;error.value=''
  try{
    result.value=await api('/market/sync',{...input.value,confirmation,dry_run:!save})
    if(save){input.value=undefined;emit('changed');await load()}
  }catch(e){error.value=(e instanceof Error && messages[e.message])||'导入失败，请检查文件和数据来源。';result.value=undefined}
  finally{busy.value=false}
}
async function select(event:Event){
  const target=event.target as HTMLInputElement,file=target.files?.[0]
  if(!file||busy.value)return
  target.value='';input.value=undefined;result.value=undefined;error.value=''
  if(file.size>4*1024*1024){error.value='文件不能超过 4 MB。';return}
  busy.value=true
  try{
    const parsed:unknown=JSON.parse(await file.text())
    if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw new Error('invalid_batch')
    input.value=parsed as Preview
  }catch{error.value='请提供一个包含补全数据的 JSON 对象。';return}
  finally{busy.value=false}
  await submit(false)
}
onMounted(load)
</script>
<template>
  <n-card title="交易日历与行情补全" class="panel">
    <template #header-extra><n-button size="small" @click="load">刷新统计</n-button></template>
    <div v-if="coverage" class="cover">
      <div>自动补全日历 <strong>{{coverage.calendar.count}}</strong> 天 · 最近日期 {{coverage.calendar.last_day||'—'}}</div>
      <div>补充日线 <strong>{{coverage.prices.count}}</strong> 条 · 最近日期 {{coverage.prices.last_day||'—'}}</div>
    </div>
    <p class="muted">可由获授权的 MCP 客户端调用 sync_market_data，或在此导入同格式文件。仅提交来源明确、范围完整的交易日历。已有日期不会被覆盖，校正请使用下方手工日历入口。</p>
    <CalendarBatch :initial-year="initialYear" @changed="load();emit('changed')"/>
    <label>预览补全文件 <input type="file" accept=".json" :disabled="busy" @change="select"></label>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="result">
      <p>{{result.status==='preview'?'待确认':result.status==='saved'?'已保存':'数据已存在'}} · 日历新增 {{result.calendar_added}} 天 · 日线新增 {{result.prices_added}} 条 · 补齐字段 {{result.prices_enriched}} 条 · 重复 {{result.prices_unchanged}} 条</p>
      <n-alert v-if="result.calendar_conflicts.length" type="warning">保留原日历的冲突日期 {{result.calendar_conflicts.join('、')}}</n-alert>
      <div v-if="result.status==='preview'&&input" class="preview">
        <strong>{{input.provider}} · {{input.tool}}</strong>
        <p>采集时间 {{stamp(input.acquired_at)}}（北京时间）。只补充日历和未复权行情，不改写报告原文、核实标记或持仓。</p>
        <p v-if="input.calendar">{{input.calendar.start_date}} 至 {{input.calendar.end_date}}，声明开市 {{input.calendar.open_dates.length}} 天。范围内未列入开市清单且本地未知的日期将按休市补入。</p>
        <details>
          <summary>检查本次文件全文</summary>
          <pre>{{JSON.stringify(input,null,2)}}</pre>
        </details>
        <n-alert v-if="result.price_conflict_count" type="error">
          {{result.price_conflict_count}} 组冲突，整批未写入。请核实日期、来源与复权方式。补录的成交量须以股或份为单位。收盘价冲突会影响估值。
          <ul><li v-for="(row,i) in result.price_conflicts" :key="i">
            {{row.trade_date}} · {{row.market}}{{row.code}} · {{row.source==='report'?'盘后归档':'补充行情'}} · {{row.fields.map(k=>quoteLabels[k]||k).join('、')}}
          </li></ul>
          <p v-if="result.price_conflict_count>result.price_conflicts.length">仅显示前 {{result.price_conflicts.length}} 组。</p>
        </n-alert>
        <n-button v-else-if="result.confirmation" type="primary" :loading="busy" @click="submit(true)">确认补全</n-button>
        <n-alert v-else type="warning">服务尚不支持锁定预览，请核对运行版本。</n-alert>
      </div>
    </template>
  </n-card>
</template>
<style scoped>
.cover{display:flex;gap:12px;flex-wrap:wrap}.cover>div{padding:10px 14px;background:var(--bg);border-radius:8px}
input{max-width:100%}
.preview{overflow-wrap:anywhere}details{margin:10px 0}summary{cursor:pointer}pre{max-height:300px;overflow:auto;white-space:pre-wrap}
</style>
