<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([BarChart,GridComponent,TooltipComponent,CanvasRenderer])
const props=defineProps<{data:unknown;title:string;dark:boolean;verified:boolean}>()
const el=ref<HTMLDivElement>()
let chart:echarts.ECharts|undefined, observer:ResizeObserver|undefined
const points=computed(()=>{
  if(!props.verified||!Array.isArray(props.data)) return []
  return props.data.flatMap(x=>{
    if(!x||typeof x.name!=='string')return []
    const raw=x.pct_change
    const value=typeof raw==='number'?raw:typeof raw==='string'&&/^-?\d+(\.\d+)?$/.test(raw)?Number(raw):NaN
    return Number.isFinite(value)&&value>=-100?[{name:x.name as string,value}]:[]
  }).slice(0,12)
})
function render(){
  if(!chart)return
  const color=props.dark?'#aab7c8':'#566579'
  chart.setOption({
    grid:{top:12,bottom:26,left:112,right:20},
    tooltip:{trigger:'axis',axisPointer:{type:'shadow'},valueFormatter:(v:unknown)=>String(v)+'%',renderMode:'richText'},
    xAxis:{type:'value',axisLabel:{color,formatter:'{value}%'},splitLine:{lineStyle:{color:props.dark?'#2c394a':'#e4e9ef'}}},
    yAxis:{type:'category',inverse:true,data:points.value.map(x=>x.name),axisLabel:{color,width:105,overflow:'truncate'}},
    series:[{type:'bar',barMaxWidth:18,data:points.value.map(x=>({value:x.value,itemStyle:{color:x.value>=0?'#d84c4c':'#29966f'}}))}]
  },true)
}
onMounted(()=>{if(el.value){chart=echarts.init(el.value);observer=new ResizeObserver(()=>chart?.resize());observer.observe(el.value);render()}})
watch([points,()=>props.dark],async()=>{await nextTick();render();chart?.resize()})
onBeforeUnmount(()=>{observer?.disconnect();chart?.dispose()})
</script>
<template><section class="chart-panel"><h3>{{title}}</h3><div v-show="points.length" ref="el" class="chart"></div><div v-if="!points.length" class="empty">暂无已核实的数值数据</div></section></template>
