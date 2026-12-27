<script setup lang="ts">
import {ref, shallowRef} from 'vue'
import {NButton, NAlert} from 'naive-ui'
import {api} from '../api'
import type {TaskProgress} from '../marketRepair'

const props=defineProps<{task:TaskProgress}>()
const emit=defineEmits<{saved:[id:number]}>()
type Result={status:string;confirmation?:string;prices_added:number;prices_enriched:number;prices_unchanged:number;
  price_conflict_count:number;price_conflicts:{market:string;code:string;trade_date:string;fields:string[]}[]}
type Batch={provider:string;tool:string;acquired_at:string;status:string;series:unknown[]}
const preview=shallowRef<{batch:Batch;result:Result}>()
const busy=ref(false),error=ref(''),confirmed=ref(false)
const messages:Record<string,string>={
  inactive_task:'任务已归档或已失效。',outside_task:'存在不属于本任务的日期或证券。',
  market_preview_changed:'数据已变化，请重新预览。',calendar_missing:'请先补全交易日历。',
  market_closed:'包含休市日期，请核对。',price_conflict:'行情冲突，整批未写入。',
  validation_failed:'请核对分组格式、日期、来源、价格精度和成交量。'
}
const path='/market/tasks/'+props.task.id+'/prices'
async function load(e:Event){
  const el=e.target as HTMLInputElement,file=el.files?.[0]
  el.value=''
  if(!file||busy.value)return
  busy.value=true
  preview.value=undefined
  confirmed.value=false
  error.value=''
  try {
    if(file.size>4194304)throw Error()
    const batch:Batch=JSON.parse(await file.text())
    if(!Array.isArray(batch.series))throw Error()
    const result=await api<Result>(path,{...batch,confirmation:null,dry_run:true})
    preview.value={batch,result}
  } catch(e){error.value=messages[(e as Error).message]||'请选择 4 MB 以内的分组 JSON。预览未完成。'}
  finally{busy.value=false}
}
async function save(){
  const item=preview.value
  if(!item?.result.confirmation||!confirmed.value||busy.value)return
  busy.value=true
  try{
    const r=await api<Result>(path,{...item.batch,confirmation:item.result.confirmation,dry_run:false})
    if(!['saved','duplicate'].includes(r.status))throw Error()
    emit('saved',props.task.id)
  }catch(e){error.value=messages[(e as Error).message]||'未确认结果，请刷新任务核对后再预览。'}
  finally{busy.value=false;preview.value=undefined}
}
</script>
<template>
  <details>
    <summary>按任务批量补入未复权日线</summary>
    <p>仅限本任务的证券和日期，每批最多 2,000 条。按证券分组，价格用字符串，成交量用股或份。示例只说明格式。</p>
    <code>{"provider":"来源","tool":"接口","acquired_at":"2026-01-05T16:00:00+08:00","status":"verified","series":[{"market":"SZ","code":"000823","price_basis":"unadjusted","bars":[{"trade_date":"2026-01-05","open":"12","high":"13","low":"11","close":"12","volume":100}]}]}</code>
    <p><label>预览分组 JSON <input type="file" accept=".json" :disabled="busy" @change="load"></label></p>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="preview">
      <p>{{preview.batch.provider}} · {{preview.batch.tool}} · {{preview.batch.acquired_at}} · {{preview.batch.series.length}} 组</p>
      <p>新增 {{preview.result.prices_added}} 条，补字段 {{preview.result.prices_enriched}} 条，重复 {{preview.result.prices_unchanged}} 条。</p>
      <details><summary>查看本批全部数据</summary><pre>{{JSON.stringify(preview.batch,null,2)}}</pre></details>
      <n-alert v-if="preview.result.price_conflict_count" type="warning">
        发现 {{preview.result.price_conflict_count}} 组冲突，整批停止。最多显示前 50 组。
        <p v-for="(row,i) in preview.result.price_conflicts" :key="i">{{row.market}}{{row.code}} {{row.trade_date}} {{row.fields.join('、')}}</p>
      </n-alert>
      <template v-else-if="preview.result.confirmation">
        <label><input type="checkbox" v-model="confirmed" :disabled="busy"> 已核实来源、范围、未复权价格及单位</label>
        <n-button size="small" :disabled="!confirmed||busy" @click="save">确认补入本批日线</n-button>
      </template>
    </template>
  </details>
</template>
<style scoped>
details{margin:10px 0;overflow-wrap:anywhere}summary{cursor:pointer;color:var(--accent)}
input,pre{max-width:100%;overflow:auto}code{font-size:12px}
</style>
