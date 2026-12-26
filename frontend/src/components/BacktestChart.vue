<script setup lang="ts">
import { formatFinance } from '../financeFormat'
import { ref,watch,onMounted,onBeforeUnmount } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent,TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { CurveRow } from '../backtest'
echarts.use([LineChart,GridComponent,TooltipComponent,CanvasRenderer])
const props=defineProps<{data:CurveRow[];mode:'equity'|'drawdown';dark:boolean}>()
const el=ref<HTMLDivElement>()
let chart:echarts.ECharts|undefined,observer:ResizeObserver|undefined
function render(){
 if(!chart)return
 const color=props.dark?'#aab7c8':'#566579', equity=props.mode==='equity'
 chart.setOption({grid:{top:12,bottom:28,left:76,right:18},
  tooltip:{trigger:'axis',renderMode:'richText',valueFormatter:(x:unknown)=>formatFinance(equity?'equity_cny':'drawdown_pct',x)?.text ?? '—'},
  xAxis:{type:'category',data:props.data.map(x=>x.trade_date),axisLabel:{color,hideOverlap:true}},
  yAxis:{type:'value',scale:equity,axisLabel:{color,formatter:equity?'{value}':'{value}%'},splitLine:{lineStyle:{color:props.dark?'#2c394a':'#e4e9ef'}}},
  series:[{name:equity?'模拟资产':'收盘回撤',type:'line',showSymbol:false,connectNulls:false,
    sampling:'lttb',data:props.data.map(x=>Number(equity?x.equity_cny:x.drawdown_pct)),
    lineStyle:{color:equity?'#347f83':'#d28b48'},itemStyle:{color:equity?'#347f83':'#d28b48'}}]},true)
 chart.resize()
}
watch([()=>props.data,()=>props.mode,()=>props.dark],render)
onMounted(()=>{if(el.value){chart=echarts.init(el.value);observer=new ResizeObserver(()=>chart?.resize());observer.observe(el.value);render()}})
onBeforeUnmount(()=>{observer?.disconnect();chart?.dispose()})
</script>
<template><section class="chart-panel"><h3>{{mode==='equity'?'模拟资产曲线':'收盘回撤曲线'}}</h3><div ref="el" class="chart"></div></section></template>
