<script setup lang="ts">
import { archiveJson } from '../archiveJson'
import { computed, defineAsyncComponent, h, ref, watch } from 'vue'
import { NCard, NInput, NButton, NTag } from 'naive-ui'
import { fieldLabel, fieldValue, qualityLabels } from '../sections'
import type { Quality } from '../api'
import GroupedValue from './GroupedValue.vue'
import { groupFields, isStockLink, layoutFields } from '../archiveFields'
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
const props=defineProps<{
  title:string; data:unknown; quality?:Quality; section?:string; archive?:string
  onStock?: (market:string, code:string, name:string, assetType?:string) => void
}>()
const article = computed(() => articleFields(props.data,props.section))
const filter=ref(''), page=ref(1), size=20
const tableBox=ref<HTMLElement>()
function obj(v:unknown):v is Record<string,unknown>{return !!v&&typeof v==='object'&&!Array.isArray(v)}
const isList=computed(()=>Array.isArray(props.data))
const rows = computed(() => (Array.isArray(props.data) ? props.data.filter(obj) : [])
  .map((row,i) => ({ row, i, groups: groupFields(row,props.section) })))
const record = computed(() => obj(props.data) ? props.data : undefined)
const card = computed(() => groupFields(record.value || {},props.section))
const pairs = computed(() => [...card.value.values()].filter(g=>!article.value?.used.has(g.key)))
const layout = computed(() => layoutFields(isList.value ? rows.value.map(r=>r.groups) : [card.value],props.section))
const expanded = ref(false)
const columns = computed(() => expanded.value ? [...layout.value.visible,...layout.value.extra] : layout.value.visible)
const filtered=computed(()=>{
  const query = filter.value.trim().toLowerCase()
  return !query ? rows.value : rows.value.filter(({row})=>archiveJson(row).toLowerCase().includes(query)
    || Object.entries(row).some(([k,v])=>fieldValue(k,v)?.toLowerCase().includes(query)))
})
const visible=computed(()=>filtered.value.slice((page.value-1)*size,page.value*size))
const pages=computed(()=>Math.max(1,Math.ceil(filtered.value.length/size)))
watch([filter,()=>props.data],()=>{page.value=1})
watch([page,filter,()=>props.data],()=>{if (tableBox.value) tableBox.value.scrollTop=0},{flush:'post'})
const marketGrid = computed(() => ['market_summary','market_sentiment','market_funds'].includes(props.section || ''))
const raw = ref(false)
watch(()=>props.data,()=>{raw.value=false;expanded.value=false})
function openStock(row:Record<string,unknown>){
  const type = row.asset_type ?? row.security_type ?? row.type
  const asset = typeof type === 'string' && /^(stock|etf)$/i.test(type) ? type : undefined
  props.onStock?.(String(row.market),String(row.code),typeof row.name === 'string' ? row.name : '',asset)
}
</script>
<template>
  <n-card class="panel" :bordered="true" size="small">
    <template #header>{{title}}</template>
    <template #header-extra><n-tag v-if="quality" size="small" :type="quality.status==='verified'?'success':quality.status==='failed'?'error':'default'">{{qualityLabels[quality.status]||quality.status}}</n-tag></template>
    <p v-if="quality?.note" class="muted">{{quality.note}}</p>
    <p v-if="quality?.source_ids?.length" class="muted small">来源：{{quality.source_ids.join(' · ')}}</p>
    <ResearchReader v-if="article" :source="article.source" :summary="article.summary"
      :title="article.title || title" :archive="archive"/>
    <p v-if="layout.combined || layout.disputed || layout.incomplete" class="muted small">
      <span v-if="layout.combined">已合并 {{layout.combined}} 组兼容字段，可在原始数据中核对。</span>
      <strong v-if="layout.disputed">有 {{layout.disputed}} 组数值或单位冲突，已并列保留原值。</strong>
      <span v-if="layout.incomplete">有 {{layout.incomplete}} 组同义字段缺值，仅展示原值，请核实后再统计。</span>
    </p>
    <template v-if="isList&&rows.length">
      <div class="table-tools">
        <n-input v-model:value="filter" placeholder="筛选本模块" clearable size="small"/>
        <span class="muted">{{filtered.length}} 条记录</span>
        <n-button v-if="layout.extra.length" size="small" :aria-pressed="expanded" @click="expanded=!expanded">
          {{expanded ? '只看主要指标' : '显示全部列'}}
        </n-button>
      </div>
      <div ref="tableBox" class="table-scroll archive-list" tabindex="0" role="region" :aria-label="title+' · 归档记录'"><table>
        <thead><tr>
          <th v-for="key in columns" :key="key" :title="[...layout.headers.get(key)!].join(' / ')">{{fieldLabel(key)}}</th>
          <th v-if="!expanded && layout.extra.length">更多指标</th>
        </tr></thead>
        <tbody><tr v-for="{row,groups,i} in visible" :key="i">
          <td v-for="key in columns" :key="key">
            <button v-if="onStock&&['code','name'].includes(key)&&isStockLink(row,section)&&row[key]&&!groups.get(key)?.conflict"
              type="button" class="text-link" @click="openStock(row)">{{row[key]}}</button>
            <GroupedValue v-else :group="groups.get(key)" :row="row"/>
          </td>
          <td v-if="!expanded && layout.extra.length">
            <details v-if="layout.extra.some(k=>groups.has(k))">
              <summary>展开指标</summary>
              <dl class="extra">
                <template v-for="key in layout.extra" :key="key">
                  <template v-if="groups.has(key)">
                    <dt :title="key">{{fieldLabel(key)}}</dt>
                    <dd><GroupedValue :group="groups.get(key)" :row="row"/></dd>
                  </template>
                </template>
              </dl>
            </details>
            <span v-else>—</span>
          </td>
        </tr></tbody>
      </table></div>
      <div class="pager"><n-button size="small" :disabled="page===1" @click="page--">上一页</n-button><span>{{page}} / {{pages}}</span><n-button size="small" :disabled="page>=pages" @click="page++">下一页</n-button></div>
    </template>
    <dl v-else-if="record && pairs.length" :class="marketGrid ? 'market-facts' : 'facts'">
      <div v-for="group in pairs" :key="group.key" class="fact"
        :class="{ metric: marketGrid && !group.conflict && !group.incomplete && formatFinance(group.fields[0],record[group.fields[0]],record) }">
        <dt :title="group.fields.join(' / ')">{{fieldLabel(group.key)}}</dt>
        <dd><GroupedValue :group="group" :row="record"/></dd>
      </div>
    </dl>
    <div v-else-if="!article && data != null && !isList && !record" class="plain-archive">{{data}}</div>
    <div v-else-if="!article" class="empty">{{quality?.status==='verified'?'本次归档无记录':'暂无可展示的数据'}}</div>
    <details v-if="pairs.length || rows.length || article" class="archive-data" :open="raw" @toggle="raw=($event.target as HTMLDetailsElement).open">
      <summary>查看原始数据</summary>
      <pre v-if="raw">{{archiveJson(data,2)}}</pre>
    </details>
  </n-card>
</template>

<style scoped>
.archive-list{max-height:max(240px,65vh);scroll-padding-top:48px}
.archive-list th{position:sticky;top:0;z-index:1;box-shadow:0 1px var(--border)}
.archive-list tr:focus-within td,.archive-list tbody tr:hover td{background:var(--bg)}
.archive-list:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.extra{display:grid;grid-template-columns:110px minmax(110px,1fr);margin:6px 0;gap:6px;white-space:normal}
.extra dt{color:var(--muted)}
.extra dd{margin:0}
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
