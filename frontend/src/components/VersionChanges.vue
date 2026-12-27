<script setup lang="ts">
import {computed,ref,shallowRef} from 'vue'
import {api,type ReportEnvelope} from '../api'
import {changedFields} from '../versionChanges'
import {fieldLabel} from '../sections'
const props=defineProps<{current:ReportEnvelope}>()
const previous=shallowRef<ReportEnvelope>(), error=ref(''),busy=ref(false)
const changes=computed(()=>previous.value?changedFields(previous.value.report,props.current.report):[])
async function compare(){
  busy.value=true;error.value=''
  const r=props.current
  try{
    const data=await api<ReportEnvelope>('/reports/'+r.report.trade_date+'?report_type='+r.report_type+'&version='+(r.version-1))
    if(data.version!==r.version-1||data.report_type!==r.report_type||data.is_test)throw Error()
    previous.value=data
  }catch{error.value='未取得上一版，可能已移入测试归档。'}
  finally{busy.value=false}
}
</script>
<template>
  <details class="panel" @toggle="($event.target as HTMLDetailsElement).open&&!busy&&!previous&&compare()">
    <summary>对比上一版 V{{current.version-1}} → V{{current.version}}</summary>
    <p v-if="error||busy">{{error||'正在读取上一版…'}}</p>
    <template v-if="previous">
      <p>按当前规则复检 · 警告 {{previous.quality.warnings.length}} → {{current.quality.warnings.length}} · 排除项 {{previous.quality.exclusions?.length||0}} → {{current.quality.exclusions?.length||0}}</p>
      <p v-if="!changes.length">各模块内容与来源未变化。</p>
      <p v-for="row in changes" :key="row.section" style="overflow-wrap:anywhere">{{fieldLabel(row.section)}} · 按行序比较 · {{row.fields.map(k=>fieldLabel(k)).join('、')}}</p>
    </template>
  </details>
</template>
