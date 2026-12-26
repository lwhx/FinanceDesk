<script setup lang="ts">
import { computed, defineAsyncComponent, h, ref, watch } from 'vue'
import { NCard, NInput, NButton, NTag } from 'naive-ui'
import { fieldLabel, fieldValue, qualityLabels } from '../sections'
import type { Quality } from '../api'
import ArchiveValue from './ArchiveValue.vue'
import { articleFields } from '../reportFields'
import { formatFinance } from '../financeFormat'

const ResearchReader = defineAsyncComponent({
  loader: () => import('./ResearchReader.vue'),
  loadingComponent: () => h('p', { class: 'muted' }, '正在排版…'),
  errorComponent: {
    props: ['source', 'summary', 'title', 'error'],
    setup: props => () => h('div', [
      h('p', '阅读器加载失败，刷新页面可重试。以下为归档原文。'),
      h('strong', props.title), h('p', props.summary), h('pre', props.source)
    ])
  },
})
const props=defineProps<{title:string;data:unknown;quality?:Quality;section?:string;archive?:string}>()
const article = computed(() => articleFields(props.data,props.section))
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
const filtered=computed(()=>{
  const query = filter.value.trim().toLowerCase()
  return !query ? rows.value : rows.value.filter(r=>JSON.stringify(r).toLowerCase().includes(query)
    || Object.entries(r).some(([k,v])=>fieldValue(k,v)?.toLowerCase().includes(query)))
})
const visible=computed(()=>filtered.value.slice((page.value-1)*size,page.value*size))
const pages=computed(()=>Math.max(1,Math.ceil(filtered.value.length/size)))
watch([filter,()=>props.data],()=>{page.value=1})
const record = computed(() => obj(props.data) ? props.data : undefined)
const pairs = computed(() => Object.entries(record.value || {}).filter(([key])=>!article.value?.used.has(key)))
const marketGrid = computed(() => ['market_summary','market_sentiment','market_funds'].includes(props.section || ''))
const raw = ref(false)
watch(()=>props.data,()=>{raw.value=false})
function symbol(r:Record<string,unknown>){return typeof r.code==='string'&&/^[0-9]{6}$/.test(r.code)&&['SH','SZ','BJ'].includes(String(r.market))}
</script>
<template>
  <n-card class="panel" :bordered="true" size="small">
    <template #header>{{title}}</template>
    <template #header-extra><n-tag v-if="quality" size="small" :type="quality.status==='verified'?'success':quality.status==='failed'?'error':'default'">{{qualityLabels[quality.status]||quality.status}}</n-tag></template>
    <p v-if="quality?.note" class="muted">{{quality.note}}</p>
    <p v-if="quality?.source_ids?.length" class="muted small">来源：{{quality.source_ids.join(' · ')}}</p>
    <ResearchReader v-if="article" :source="article.source" :summary="article.summary"
      :title="article.title || title" :archive="archive"/>
    <template v-if="isList&&rows.length">
      <div class="table-tools"><n-input v-model:value="filter" placeholder="筛选本模块" clearable size="small"/><span class="muted">{{filtered.length}} 条记录</span></div>
      <div class="table-scroll"><table><thead><tr><th v-for="key in columns" :key="key" :title="key">{{fieldLabel(key)}}</th></tr></thead>
      <tbody><tr v-for="(row,i) in visible" :key="i"><td v-for="key in columns" :key="key">
        <button class="text-link" v-if="['code','name'].includes(key)&&symbol(row)" @click="emit('stock',String(row.market),String(row.code))">{{row[key] || '—'}}</button>
        <ArchiveValue v-else :field="key" :value="row[key]" :row="row"/>
      </td></tr></tbody></table></div>
      <div class="pager"><n-button size="small" :disabled="page===1" @click="page--">上一页</n-button><span>{{page}} / {{pages}}</span><n-button size="small" :disabled="page>=pages" @click="page++">下一页</n-button></div>
    </template>
    <dl v-else-if="pairs.length" :class="marketGrid ? 'market-facts' : 'facts'">
      <div v-for="[key,value] in pairs" :key="key" class="fact"
        :class="{ metric: marketGrid && formatFinance(key,value,record) }">
        <dt :title="key">{{fieldLabel(key)}}</dt>
        <dd><ArchiveValue :field="key" :value="value" :row="record"/></dd>
      </div>
    </dl>
    <div v-else-if="!article && data != null && !isList && !record" class="plain-archive">{{data}}</div>
    <div v-else-if="!article" class="empty">{{quality?.status==='verified'?'本次归档无记录':'暂无可展示的数据'}}</div>
    <details v-if="pairs.length || rows.length || article" class="archive-data" :open="raw" @toggle="raw=($event.target as HTMLDetailsElement).open">
      <summary>查看原始数据</summary>
      <pre v-if="raw">{{JSON.stringify(data,null,2)}}</pre>
    </details>
  </n-card>
</template>

<style scoped>
.facts .fact{display:contents}
.fact dd{min-width:0}
.market-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,155px),1fr));gap:10px;margin:6px 0}
.market-facts .fact{min-width:0;overflow-wrap:anywhere}
.market-facts dt{font-size:13px;color:var(--muted)}
.market-facts dd{margin:4px 0 0;white-space:pre-wrap}
.market-facts .fact:not(.metric){grid-column:1/-1}
.market-facts .metric{background:var(--bg);border-radius:8px;padding:12px}
.metric dd{font-size:18px;font-weight:600}
@media(max-width:520px){
  .market-facts{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
  .market-facts .metric{padding:10px 8px}
  .metric dd{font-size:16px}
}
.archive-data{margin-top:14px;font-size:13px;color:var(--muted)}
.archive-data pre{max-height:320px;overflow:auto;color:var(--text)}
.plain-archive{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
