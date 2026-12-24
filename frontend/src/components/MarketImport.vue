<script setup lang="ts">
import { onMounted,ref } from 'vue'
import { NCard,NButton,NAlert } from 'naive-ui'
import { api } from '../api'
type Coverage={count:number;last_day:string|null}
type Result={status:string;calendar_added:number;calendar_conflicts:string[];prices_added:number;prices_enriched:number;prices_unchanged:number}
const emit=defineEmits<{changed:[]}>()
const coverage=ref<{calendar:Coverage;prices:Coverage}>(),result=ref<Result>()
const error=ref(''),busy=ref(false)
let input:Record<string,unknown>|undefined
const messages:Record<string,string>={calendar_missing:'请先补全交易日历。',market_closed:'日线包含已标记休市的日期。',price_conflict:'与已有补充行情冲突，整批未写入。',validation_failed:'请核对来源、完整日历范围、采集时间与未复权价格。'}
async function load(){try{coverage.value=await api('/market/status')}catch{error.value='无法加载同步状态'}}
async function submit(save:boolean){
  if(!input||busy.value)return
  busy.value=true;error.value=''
  try{
    result.value=await api('/market/sync',{...input,dry_run:!save})
    if(save){input=undefined;emit('changed');await load()}
  }catch(e){error.value=(e instanceof Error && messages[e.message])||'导入失败，请检查文件和数据来源。';result.value=undefined}
  finally{busy.value=false}
}
async function select(event:Event){
  const target=event.target as HTMLInputElement,file=target.files?.[0]
  if(!file||busy.value)return
  target.value='';input=undefined;result.value=undefined;error.value=''
  if(file.size>4*1024*1024){error.value='文件不能超过 4 MB。';return}
  busy.value=true
  try{
    const parsed:unknown=JSON.parse(await file.text())
    if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw new Error('invalid_batch')
    input=parsed as Record<string,unknown>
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
    <label>预览补全文件 <input type="file" accept=".json" :disabled="busy" @change="select"></label>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="result">
      <p>{{result.status==='preview'?'待确认':result.status==='saved'?'已保存':'数据已存在'}} · 日历新增 {{result.calendar_added}} 天 · 日线新增 {{result.prices_added}} 条 · 补齐字段 {{result.prices_enriched}} 条 · 重复 {{result.prices_unchanged}} 条</p>
      <n-alert v-if="result.calendar_conflicts.length" type="warning">保留原日历的冲突日期 {{result.calendar_conflicts.join('、')}}</n-alert>
      <n-button v-if="result.status==='preview'" type="primary" :loading="busy" @click="submit(true)">确认补全</n-button>
    </template>
  </n-card>
</template>
<style scoped>
.cover{display:flex;gap:12px;flex-wrap:wrap}.cover>div{padding:10px 14px;background:var(--bg);border-radius:8px}
input{max-width:100%}
</style>
