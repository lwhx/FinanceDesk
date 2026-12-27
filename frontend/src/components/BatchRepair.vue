<script setup lang="ts">
import {onBeforeUnmount,ref,shallowRef,nextTick} from 'vue'
import {draftKey} from '../repairTools'
import {sessionTitle} from '../marketSessions'
import type {ReportKey} from '../recheck'
import type {Receipt} from '../api'
import ReportImport from './ReportImport.vue'
const props=defineProps<{scope:ReportKey[];disabled:boolean;templateCheck?:boolean}>()
const emit=defineEmits<{saved:[r:Receipt]}>()
type Item={name:string;key:ReportKey;id:string}
const panels=new Map<string,InstanceType<typeof ReportImport>>()
const items=shallowRef<Item[]>([]),errors=ref<string[]>([]),busy=ref(false),done=ref(0)
let generation=0
function reset(){
  generation++;items.value=[];errors.value=[];done.value=0;panels.clear()
}
onBeforeUnmount(reset)
function register(id:string,panel:unknown){
  if(panel)panels.set(id,panel as InstanceType<typeof ReportImport>)
  else panels.delete(id)
}
async function preview(event:Event){
  const field=event.target as HTMLInputElement,files=Array.from(field.files??[])
  field.value=''
  if(!files.length||busy.value)return
  reset()
  if(files.length>10||files.some(f=>f.size>4194304)||files.reduce((n,f)=>n+f.size,0)>16777216){
    errors.value=['每批最多 10 份，每份最多 4 MiB，合计不超过 16 MiB。'];return
  }
  busy.value=true
  const id=generation,scope=props.scope.slice(),unique=new Set<string>()
  try{
    await nextTick()
    for(const file of files){
      try{
        const raw=await file.text()
        if(id!==generation)return
        const key=draftKey(raw,scope)
        const identity=key.trade_date+'/'+key.report_type
        if(unique.has(identity)){errors.value.push(file.name+' · 同日同时段重复，已跳过');continue}
        unique.add(identity)
        const item={name:file.name,key,id:id+'-'+identity}
        items.value=[...items.value,item]
        await nextTick()
        if(id!==generation)return
        const panel=panels.get(item.id)
        if(!panel)throw Error()
        await panel.previewDraft(raw)
      }catch{errors.value.push(file.name+' · 请核对正式稿、已复检范围和基准版本')}
      finally{done.value++}
    }
  }finally{busy.value=false}
}
</script>
<template>
  <details class="card">
    <summary>批量修订预览与修复前后对比</summary>
    <p>先复检，再从质量明细下载修订底稿。选择已补充证据的 JSON，按日期、时段和基准版本匹配已复检报告。最多 10 份，逐份预检，保留原始数字。</p>
    <p>只预览，不批量写入。核对每份报告的指标和字段变化后单独确认，新增版本可能触发现有订阅。切换目录后仍以各自预检的基准版为准。</p>
    <fieldset :disabled="busy">
      <input type="file" aria-label="批量预检修订底稿" accept=".json,application/json" multiple :disabled="disabled||!scope.length||!!items.length" @change="preview">
      <button type="button" @click="reset">清空本批</button>
      <span role="status">已处理 {{done}} 份</span>
      <p v-for="(err,index) in errors" :key="index">{{err}}</p>
      <section v-for="item in items" :key="item.id">
        <h4>{{item.name}} · {{item.key.trade_date}} {{sessionTitle(item.key.report_type)}} V{{item.key.version}}</h4>
        <ReportImport batch :template-check="templateCheck" :revision="item.key" :ref="el=>register(item.id,el)" @saved="emit('saved',$event)"/>
      </section>
    </fieldset>
  </details>
</template>
<style scoped>fieldset{border:0;padding:0;min-width:0}input{max-width:100%}summary{cursor:pointer}section{overflow-wrap:anywhere;border-top:1px solid var(--border)}</style>
