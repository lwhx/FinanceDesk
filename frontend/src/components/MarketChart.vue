<script setup lang="ts">
import { formatFinance } from '../financeFormat'
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import type { ReportQuality } from '../api'
import type { DailySection } from '../marketSeries'
import { chartSummary } from '../qualityHints'
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([BarChart,GridComponent,TooltipComponent,CanvasRenderer])
const props=defineProps<{
  data:unknown
  title:string
  dark:boolean
  verified:boolean
  section?:DailySection
  quality?:ReportQuality
}>()
const summary=computed(()=>props.section && props.quality ? chartSummary(props.quality,props.section) : '')
const el=ref<HTMLDivElement>()
let chart:echarts.ECharts|undefined, observer:ResizeObserver|undefined
const points=computed(()=>{
  // For partial modules dailySeries already restricts the input to server-approved rows.
  const partial = props.section && props.quality?.modules[props.section] === 'partial'
    && props.quality.rows?.[props.section]?.usable_indices.length
  if((!props.verified&&!partial)||!Array.isArray(props.data)) return []
  return props.data.flatMap(x=>{
    if(!x||typeof x.name!=='string')return []
    const raw=x.pct_change
    const value=typeof raw==='number'?raw:typeof raw==='string'&&/^-?\d+(\.\d+)?$/.test(raw)?Number(raw):NaN
    return Number.isFinite(value)&&value>=-100?[{name:(x.name as string)+(x.displayOnly?' *':''),value,legacy:x.displayOnly===true}]:[]
  }).slice(0,12)
})
function render(){
  if(!el.value||!points.value.length)return
  if(!chart){
    chart=echarts.init(el.value)
    observer=new ResizeObserver(()=>chart?.resize())
    observer.observe(el.value)
  }
  const color=props.dark?'#aab7c8':'#566579'
  const up=props.dark?'#ff9191':'#be333c',down=props.dark?'#57d7ac':'#087652'
  chart.setOption({
    grid:{top:12,bottom:26,left:112,right:20},
    tooltip:{trigger:'axis',axisPointer:{type:'shadow'},valueFormatter:(v:unknown)=>formatFinance('pct_change',v)?.text ?? '—',renderMode:'richText'},
    xAxis:{type:'value',axisLabel:{color,formatter:'{value}%'},splitLine:{lineStyle:{color:props.dark?'#2c394a':'#e4e9ef'}}},
    yAxis:{type:'category',inverse:true,data:points.value.map(x=>x.name),axisLabel:{color,width:105,overflow:'truncate'}},
    series:[{type:'bar',barMaxWidth:18,data:points.value.map(x=>({value:x.value,itemStyle:{color:x.value>0?up:x.value<0?down:color}}))}]
  },true)
}
onMounted(render)
watch([points,()=>props.dark],async()=>{await nextTick();render();if(points.value.length)chart?.resize()})
onBeforeUnmount(()=>{observer?.disconnect();chart?.dispose()})
</script>
<template>
  <section class="chart-panel">
    <h3>{{title}}</h3>
    <p v-if="summary" class="muted small info">{{summary}}</p>
    <div v-show="points.length" ref="el" class="chart"></div>
    <p v-if="points.some(p=>p.legacy)" class="muted small info">* 旧记录缺少稳定标识，仅展示，不计入统计。</p>
    <p v-if="!points.length" class="muted small info">{{section?'可在「每日复盘」查看数据来源与核实说明。':'本期缺少覆盖完整的有效记录。'}}</p>
  </section>
</template>
<style scoped>
.info{margin:5px 0 0;line-height:1.65;overflow-wrap:anywhere}
</style>
