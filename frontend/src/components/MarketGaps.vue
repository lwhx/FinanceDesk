<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { NAlert, NButton, NCard } from 'naive-ui'
import { api, type Stock } from '../api'
import { repairTask } from '../marketRepair'
import { beijingToday } from '../portfolio'

const props=defineProps<{stock?:Stock;range?:{start:string;end:string;symbol:string}}>()
const emit=defineEmits<{import:[]}>()
const reasons={calendar_missing:'日历未知',close_missing:'缺少有效收盘价',ohlc_missing:'仅有收盘价',price_conflict:'价格冲突',volume_conflict:'成交量冲突'}
type Gap={trade_date:string;reason:keyof typeof reasons}
type Coverage={market:string;code:string;start_date:string;end_date:string;sessions:number;complete:number;items:Gap[]}
const market=ref('SZ'),code=ref(''),today=beijingToday()
const end=ref(today),start=ref(new Date(Date.parse(today)-89*86400000).toISOString().slice(0,10))
const result=ref<Coverage>(),error=ref(''),busy=ref(false)
const counts=computed(()=>Object.entries(reasons).map(([key,label])=>({label,count:result.value?.items.filter(x=>x.reason===key).length||0})))
let request=0
function reset(){request++;result.value=undefined;busy.value=false;error.value=''}
watch(()=>props.stock,s=>{if(s){market.value=s.market;code.value=s.code}reset()},{immediate:true})
watch([market,code,start,end],reset,{flush:'sync'})
function followChart(){
  const r=props.range
  if(!props.stock||!r||r.symbol!==props.stock.market+props.stock.code)return
  market.value=props.stock.market
  code.value=props.stock.code
  start.value=r.start
  end.value=r.end
  void load()
}
async function load(){
  reset()
  if(!/^[0-9]{6}$/.test(code.value)){error.value='请输入六位证券代码。';return}
  if(!start.value||!end.value||end.value<start.value||end.value>today||Date.parse(end.value)-Date.parse(start.value)>=366*86400000){
    error.value='选择截至北京时间今天的连续 1 至 366 个自然日。';return
  }
  busy.value=true
  const n=request
  try{
    const query=new URLSearchParams({market:market.value,code:code.value,start_date:start.value,end_date:end.value})
    const data=await api<Coverage>('/market/gaps?'+query)
    if(n===request)result.value=data
  }catch{if(n===request)error.value='缺失清单读取失败，请核对市场、日期及服务版本。'}
  finally{if(n===request)busy.value=false}
}
function download(data:Coverage){
  const url=URL.createObjectURL(new Blob([JSON.stringify({...data,price_basis:'unadjusted',reasons},null,2)],{type:'application/json'}))
  const a=document.createElement('a')
  a.href=url
  a.download=[data.market+data.code,data.start_date,data.end_date,'gaps.json'].join('-')
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
</script>
<template>
  <n-card size="small" class="panel" title="历史行情缺失清单">
    <p v-if="stock" class="small muted">本清单按起止自然日内的已知开市日计算，默认最近 90 个自然日。对照上图时请使用图表显示的起止日期。</p>
    <form class="table-tools" @submit.prevent="load">
      <strong v-if="stock">{{market}}{{code}} {{stock.name}}</strong>
      <template v-else>
        <label>市场 <select v-model="market"><option>SH</option><option>SZ</option><option>BJ</option></select></label>
        <label>证券代码 <input v-model.trim="code" placeholder="六位代码" inputmode="numeric" maxlength="6"></label>
      </template>
      <n-button v-if="stock&&range?.symbol===stock.market+stock.code" size="small" :disabled="busy" @click="followChart">按 K 线区间查询</n-button>
      <label>起始日 <input v-model="start" type="date" min="1990-01-01" :max="today"></label>
      <label>截止日 <input v-model="end" type="date" min="1990-01-01" :max="today"></label>
      <n-button attr-type="submit" size="small" :loading="busy">检查缺失行情</n-button>
      <n-button v-if="result?.items.length" size="small" @click="download(result)">导出缺失清单</n-button>
      <n-button size="small" @click="emit('import')">预览补全文件</n-button>
    </form>
    <p class="muted small">按已收盘的交易日检查正式盘后归档和补充行情，单次最多 366 个自然日。未知日历单列，停牌或上市前可能没有报价。请先核实原因，勿推算价格或补零。</p>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="result">
      <div class="table-tools"><strong>完整日 K {{result.complete}} / {{result.sessions}} 天</strong>
        <span v-for="x in counts" :key="x.label">{{x.label}} {{x.count}} 天</span>
      </div>
      <details v-if="result.items.length">
        <summary>生成 MCP 补全任务</summary>
        <p>将下方内容复制给已连接数据源和 FinanceDesk 的客户端。查询需要 market.read、research.read，补录另需 market.sync。默认授权仅支持投递报告。</p>
        <textarea aria-label="MCP 补全任务" readonly rows="6" :value="repairTask(result.market,result.code,result.start_date,result.end_date)" @focus="($event.target as HTMLTextAreaElement).select()"></textarea>
      </details>
      <div v-if="result.items.length" class="table-scroll gaps">
        <table>
          <thead><tr><th>日期</th><th>待核对</th><th>建议操作</th></tr></thead>
          <tbody><tr v-for="x in result.items" :key="x.trade_date+x.reason">
            <td>{{x.trade_date}}</td><td>{{reasons[x.reason]}}</td>
            <td>{{x.reason==='calendar_missing'?'核对完整交易日历后再查':x.reason==='volume_conflict'?'核对归档和补录成交量的单位，冲突量不参与日线展示':x.reason==='price_conflict'?'核对归档与补充行情，勿重复覆盖':x.reason==='ohlc_missing'?'核实开高低及同口径收盘价':'核对交易状态及当日未复权行情'}}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-else>{{result.sessions?'已知交易日均有完整开高低收。':'该范围内暂无已收盘的交易日。'}}</p>
    </template>
  </n-card>
</template>
<style scoped>
input,select{border:1px solid var(--border);border-radius:6px;background:var(--bg);color:inherit;padding:6px;max-width:100%}
label{max-width:100%}
summary{cursor:pointer}details{margin:10px 0;overflow-wrap:anywhere}
textarea{width:100%;box-sizing:border-box;background:var(--bg);border:1px solid var(--border);color:inherit;padding:8px}
.gaps{max-height:294px}
th{position:sticky;top:0;background:var(--bg)}
</style>
