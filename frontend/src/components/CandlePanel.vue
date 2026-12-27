<script setup lang="ts">
import {exclusionNotice, priceConflict, quoteLabels, sourceLabel, supplementReason, reviewVersion, type QuoteEvidence, type FieldSource, type QuoteExclusion} from '../marketRepair'
import FinanceValue from './FinanceValue.vue'
import {ref,computed,watch,onMounted,onBeforeUnmount,nextTick} from 'vue'
import {NCard,NButton,NAlert} from 'naive-ui'
import * as echarts from 'echarts/core'
import {CandlestickChart,LineChart} from 'echarts/charts'
import {GridComponent,TooltipComponent,DataZoomComponent} from 'echarts/components'
import {CanvasRenderer} from 'echarts/renderers'
import {api,type Stock,type StockEntry} from '../api'
import {quoteContext} from '../financeFormat'
import {beijingToday} from '../portfolio'
echarts.use([CandlestickChart,LineChart,GridComponent,TooltipComponent,DataZoomComponent,CanvasRenderer])
interface Bar {field_sources?:Record<string,FieldSource>;open:string|null;high:string|null;low:string|null;close:string;source:string;version?:number;volume:number|null}
interface Row {trade_date:string;bar:Bar|null;conflict_fields?:string[];volume_sources?:FieldSource[];conflict_evidence?:QuoteEvidence[];excluded_supplement?:QuoteEvidence[]}
const props=defineProps<{stock:Stock;dark:boolean;entries?:StockEntry[]}>()
const emit=defineEmits<{review:[day:string,version:number,session:'post_market'];supplement:[];range:[range?:{start:string;end:string;symbol:string}]}>()
const instrument=computed(()=>quoteContext(props.stock, props.entries))
const rows=ref<Row[]>([]),end=ref(beijingToday()),size=ref(60),busy=ref(false),error=ref(''),conflicts=ref<string[]>([])
const volumeConflicts=ref<string[]>([])
const latestExcluded=ref<QuoteExclusion|null>(null)
const audit=computed(()=>rows.value.flatMap(r=>{
  const entries=[...(r.conflict_evidence??[]),...(r.excluded_supplement??[])]
  return entries.length?[{day:r.trade_date,entries,version:reviewVersion(entries),
    supplement:entries.some(e=>!e.source.version)}]:[]
}).reverse())
const otherConflicts=computed(()=>rows.value
  .filter(row=>row.trade_date!==latestExcluded.value?.trade_date && conflicts.value.includes(row.trade_date))
  .map(row=>row.trade_date+' · '+priceConflict(row.conflict_fields)))
const el=ref<HTMLDivElement>(),active=ref<number|null>(null)
let instance:echarts.ECharts|undefined,observer:ResizeObserver|undefined,seq=0
const available=computed(()=>rows.value.filter(x=>x.bar))
const notice=computed(()=>exclusionNotice(latestExcluded.value,available.value.at(-1)?.trade_date))
const selected=computed(()=>active.value===null?available.value[available.value.length-1]:rows.value[active.value])
const full=computed(()=>available.value.filter(x=>x.bar?.open))
function paint(){
  if(!instance)return
  const label=props.dark?'#a6b6cc':'#5e7084'
  const up=props.dark?'#ff7777':'#c63b42',down=props.dark?'#38c297':'#168362'
  const data=rows.value.map(({bar:b})=>b?.open?[Number(b.open),Number(b.close),Number(b.low),Number(b.high)]:'-')
  instance.setOption({animation:false,grid:{left:54,right:16,top:12,bottom:70},
    xAxis:{type:'category',data:rows.value.map(r=>r.trade_date),axisLabel:{color:label,hideOverlap:true}},
    yAxis:{type:'value',scale:true,axisLabel:{color:label},splitLine:{lineStyle:{color:props.dark?'#354154':'#e0e7ec'}}},
    tooltip:{trigger:'axis',renderMode:'richText',axisPointer:{type:'cross'},showContent:false},
    dataZoom:[{type:'inside',zoomOnMouseWheel:'ctrl',moveOnMouseMove:false},{type:'slider',bottom:6,height:22,showDetail:false}],
    series:[{name:'日 K',type:'candlestick',data,itemStyle:{color:up,color0:down,borderColor:up,borderColor0:down,borderColorDoji:label}},
      {name:'收盘',type:'line',connectNulls:false,showSymbol:true,symbolSize:4,
        lineStyle:{color:'#498bc0',width:1.25},itemStyle:{color:'#498bc0'},
        data:rows.value.map(r=>r.bar?Number(r.bar.close):null)}]},true)
  instance.resize()
}
async function load(){
  const id=++seq
  emit("range")
  rows.value=[];active.value=null;error.value='';conflicts.value=[];volumeConflicts.value=[];latestExcluded.value=null;busy.value=true
  try{
    const query=new URLSearchParams({market:props.stock.market,code:props.stock.code,limit:String(size.value),end_date:end.value})
    const data=await api<{items:Row[];conflicts:string[];volume_conflicts?:string[];latest_excluded?:QuoteExclusion|null}>('/market/chart?'+query)
    if(id!==seq)return
    if(data.items.length)emit("range",{start:data.items[0].trade_date,end:data.items[data.items.length-1].trade_date,symbol:props.stock.market+props.stock.code})
    rows.value=data.items;conflicts.value=data.conflicts;volumeConflicts.value=data.volume_conflicts??[]
    latestExcluded.value=data.latest_excluded??null
  }catch{if(id===seq)error.value='日线加载失败，请检查日期。'}
  finally{if(id===seq){busy.value=false;await nextTick();paint()}}
}
onMounted(()=>{
  if(el.value){
    instance=echarts.init(el.value)
    instance.on('updateAxisPointer',(event:unknown)=>{
      const index=(event as {axesInfo?:{value:number}[]}).axesInfo?.[0]?.value
      active.value=index!==undefined&&Number.isInteger(index)?index:null
    })
    observer=new ResizeObserver(()=>instance?.resize());observer.observe(el.value)
  }
  void load()
})
watch([()=>props.stock.market,()=>props.stock.code,size,end],load)
watch(()=>props.dark,paint)
onBeforeUnmount(()=>{seq++;observer?.disconnect();instance?.dispose()})
</script>
<template>
  <n-card class="panel" :title="stock.market+stock.code+' · 未复权日 K'">
    <div class="controls">
      <n-button v-for="n in [20,60,120,250]" :key="n" size="small" :type="size===n?'primary':'default'" @click="size=n">{{n}} 日</n-button>
      <label>截至 <input type="date" v-model="end" :max="beijingToday()"></label>
    </div>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <n-alert v-if="notice" type="warning">{{notice}}</n-alert>
    <n-alert v-if="otherConflicts.length" type="warning"><div v-for="issue in otherConflicts" :key="issue">{{issue}}</div></n-alert>
    <n-alert v-if="volumeConflicts.length" type="warning">成交量冲突已留空 {{volumeConflicts.join('、')}}。价格另行核对。</n-alert>
    <details v-if="audit.length" class="audit">
      <summary>核对报价冲突与未采纳补充行情 · {{audit.length}} 天</summary>
      <p class="small muted">只列争议或排除字段。收盘来源不合格时整条补充日线停用，开高低任一来源不合格时整组留空。请对照原始凭证，保留历史记录，勿直接覆盖。</p>
      <div v-for="d in audit" :key="d.day" class="audit-day">
        <strong>{{d.day}}</strong>
        <div v-for="(entry,i) in d.entries" :key="i">
          {{quoteLabels[entry.field]}} <FinanceValue :field="entry.field" :row="instrument" :value="entry.value"/>
          {{entry.field==='volume'?' 股或份':''}} · {{entry.reason?supplementReason(entry.reason):entry.field==='volume'?'成交量冲突':'报价冲突'}} · {{sourceLabel(entry.source)}}
          <code v-if="entry.source.original_field">{{entry.source.original_field}}</code>
        </div>
        <n-button v-if="d.version" size="small" @click="emit('review',d.day,d.version,'post_market')">复检修订盘后 V{{d.version}}</n-button>
        <n-button v-if="d.supplement" size="small" @click="emit('supplement')">核对补充行情</n-button>
      </div>
    </details>
    <div v-if="selected" class="reading">
      <strong>{{selected.trade_date}}</strong><span>开 <FinanceValue field="open" :row="instrument" :value="selected.bar?.open"/></span>
      <span>高 <FinanceValue field="high" :row="instrument" :value="selected.bar?.high"/></span><span>低 <FinanceValue field="low" :row="instrument" :value="selected.bar?.low"/></span>
      <span>收 <FinanceValue field="close" :row="instrument" :value="selected.bar?.close"/></span>
      <span>成交量 <FinanceValue field="volume" :value="selected.bar?.volume"/>{{ selected.bar?.volume!=null ? ' 股或份' : '' }}</span>
      <small>{{!selected.bar?'未取得':selected.bar.source==='report'?'盘后 V'+selected.bar.version:'补充日线'}}</small>
    </div>
    <div v-show="available.length" ref="el" class="candle" role="img" :aria-label="stock.code+' 日线图，详细价格可展开查看'"></div>
    <div v-if="!error&&!notice&&!available.length" class="empty">{{busy?'正在读取日线…':'所选时段暂无已核实收盘价'}}</div>
    <p class="muted small">图表范围 {{rows.length}} 个交易日（{{rows[0]?.trade_date}} 至 {{rows.at(-1)?.trade_date}}，含缺失日期） · 收盘 {{available.length}} 条 · 完整 K 线 {{full.length}} 条。红涨绿跌，蓝线为收盘价。仅有收盘价时不推算开高低。</p>
    <details v-if="available.length"><summary>查看日线明细</summary>
      <div class="table-scroll"><table><thead><tr><th>日期</th><th>开盘</th><th>最高</th><th>最低</th><th>收盘</th><th>成交量（股或份）</th><th>行情来源</th></tr></thead>
        <tbody><tr v-for="r in [...available].reverse()" :key="r.trade_date"><td>{{r.trade_date}}</td>
          <td v-for="field in (['open','high','low','close'] as const)" :key="field"><FinanceValue :field="field" :row="instrument" :value="r.bar?.[field]"/></td>
          <td><FinanceValue field="volume" :value="r.bar?.volume"/></td>
          <td><details v-if="r.bar?.field_sources"><summary>按字段核对</summary>
            <template v-for="(source,key) in r.bar.field_sources" :key="key">
              <div v-if="key!=='volume'||!r.volume_sources" class="source">{{quoteLabels[key]||key}} · {{sourceLabel(source)}}</div>
            </template>
            <div v-for="(source,i) in r.volume_sources" :key="'volume'+i" class="source">成交量{{volumeConflicts.includes(r.trade_date)?'（冲突）':''}} · {{sourceLabel(source)}}</div>
          </details><span v-else>—</span></td></tr></tbody>
      </table></div></details>
  </n-card>
</template>
<style scoped>
.audit{margin-block:10px;overflow-wrap:anywhere;color:var(--text)}
.audit summary{font-weight:600;color:var(--muted)}
.audit-day{padding:8px 0;border-top:1px solid var(--border)}
.audit-day>div{padding:4px 0}
.audit-day button{margin:4px 6px 0 0}
.source{width:260px;white-space:normal;overflow-wrap:anywhere}
.controls,.reading{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.reading{font-variant-numeric:tabular-nums;background:var(--bg);border-radius:8px;padding:10px;margin-top:12px}
.controls input{padding:5px;border:1px solid var(--border);background:var(--panel);color:var(--text);border-radius:6px}
.candle{width:100%;height:clamp(240px,45vw,365px)}summary{cursor:pointer}.table-scroll{max-height:320px}
</style>
