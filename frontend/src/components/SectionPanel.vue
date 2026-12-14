<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NCard, NInput, NButton, NTag } from 'naive-ui'
import { fields, qualityLabels } from '../sections'
import type { Quality } from '../api'
const props=defineProps<{title:string;data:unknown;quality?:Quality}>()
const emit=defineEmits<{stock:[market:string,code:string]}>()
const filter=ref(''), page=ref(1), size=20
function obj(v:unknown):v is Record<string,unknown>{return !!v&&typeof v==='object'&&!Array.isArray(v)}
const rows=computed(()=>Array.isArray(props.data)?props.data.filter(obj):[])
const isList=computed(()=>Array.isArray(props.data))
const columns=computed(()=>{
  const keys=new Set<string>()
  for(const row of rows.value) Object.keys(row).forEach(k=>keys.add(k))
  return ['code','name','market',...Array.from(keys).filter(k=>!['code','name','market'].includes(k))].filter(k=>keys.has(k))
})
const filtered=computed(()=>rows.value.filter(r=>!filter.value||JSON.stringify(r).toLowerCase().includes(filter.value.toLowerCase())))
const visible=computed(()=>filtered.value.slice((page.value-1)*size,page.value*size))
const pages=computed(()=>Math.max(1,Math.ceil(filtered.value.length/size)))
watch([filter,()=>props.data],()=>{page.value=1})
const pairs=computed(()=>obj(props.data)?Object.entries(props.data):[])
function val(v:unknown){if(v===null||v===undefined||v==='')return '—';if(typeof v==='boolean')return v?'是':'否';return typeof v==='object'?JSON.stringify(v,null,2):String(v)}
function url(v:unknown){if(typeof v!=='string')return '';try{const u=new URL(v);return ['http:','https:'].includes(u.protocol)?u.href:''}catch{return ''}}
function symbol(r:Record<string,unknown>){return typeof r.code==='string'&&/^[0-9]{6}$/.test(r.code)&&['SH','SZ','BJ'].includes(String(r.market))}
</script>
<template>
  <n-card class="panel" :bordered="true" size="small">
    <template #header>{{title}}</template>
    <template #header-extra><n-tag v-if="quality" size="small" :type="quality.status==='verified'?'success':quality.status==='failed'?'error':'default'">{{qualityLabels[quality.status]||quality.status}}</n-tag></template>
    <p v-if="quality?.note" class="muted">{{quality.note}}</p>
    <p v-if="quality?.source_ids?.length" class="muted small">来源：{{quality.source_ids.join(' · ')}}</p>
    <template v-if="isList&&rows.length">
      <div class="table-tools"><n-input v-model:value="filter" placeholder="筛选本模块" clearable size="small"/><span class="muted">{{filtered.length}} 条记录</span></div>
      <div class="table-scroll"><table><thead><tr><th v-for="key in columns" :key="key">{{fields[key]||key}}</th></tr></thead>
      <tbody><tr v-for="(row,i) in visible" :key="i"><td v-for="key in columns" :key="key">
        <button class="text-link" v-if="['code','name'].includes(key)&&symbol(row)" @click="emit('stock',String(row.market),String(row.code))">{{val(row[key])}}</button>
        <a v-else-if="key==='url'&&url(row[key])" :href="url(row[key])" target="_blank" rel="noopener noreferrer">查看原文 ↗</a>
        <details v-else-if="row[key]!==null&&typeof row[key]==='object'"><summary>查看详情</summary><pre>{{val(row[key])}}</pre></details>
        <span v-else>{{val(row[key])}}</span>
      </td></tr></tbody></table></div>
      <div class="pager"><n-button size="small" :disabled="page===1" @click="page--">上一页</n-button><span>{{page}} / {{pages}}</span><n-button size="small" :disabled="page>=pages" @click="page++">下一页</n-button></div>
    </template>
    <dl v-else-if="pairs.length" class="facts"><template v-for="[key,value] in pairs" :key="key"><dt>{{fields[key]||key}}</dt><dd><a v-if="key==='url'&&url(value)" :href="url(value)" target="_blank" rel="noopener noreferrer">查看原文 ↗</a><pre v-else-if="value!==null&&typeof value==='object'">{{val(value)}}</pre><span v-else>{{val(value)}}</span></dd></template></dl>
    <div v-else class="empty">{{quality?.status==='verified'?'本次归档无记录':'暂无可展示的数据'}}</div>
  </n-card>
</template>
