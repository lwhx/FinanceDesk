<script setup lang="ts">
import PositionComparison from './PositionComparison.vue'
import { formatFinance } from '../financeFormat'
import FinanceValue from './FinanceValue.vue'
import { onMounted, ref, watch, computed, onBeforeUnmount } from 'vue'
import { NCard,NButton,NTag,NAlert } from 'naive-ui'
import PortfolioSync from './PortfolioSync.vue'
import { api } from '../api'
import { beijingToday,errorText,type Ledger,type Snapshot } from '../portfolio'
import { qualityLabels } from '../sections'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent,TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([LineChart,GridComponent,TooltipComponent,CanvasRenderer])
const props=defineProps<{marketEpoch:number;reportDate:string;reportVersion?:number;dark:boolean}>()
const emit=defineEmits<{stock:[market:string,code:string,name:string,assetType?:string];journal:[openingDate?:string]}>()
const today=beijingToday(),asOf=ref(today),useVersion=ref(false)
const ledger=ref<Ledger|null>(null),history=ref<Snapshot[]>([]),error=ref(''),historyError=ref(''),busy=ref(false),historyBusy=ref(false)
let sequence=0,historySequence=0
const metrics=computed(()=>[{key:'total_pnl_cny',label:'累计总盈亏'},{key:'cost_cny',label:'剩余持仓成本'},{key:'market_value_cny',label:'持仓市值'},{key:'realized_pnl_cny',label:'已实现盈亏'},{key:'unrealized_pnl_cny',label:'浮动盈亏'},{key:'fees_cny',label:'累计录入交易费'},{key:'realized_return_pct',label:'已卖出成本收益率'}])
async function load(){
  const seq=++sequence
  ledger.value=null;error.value='';busy.value=false
  if(!asOf.value||asOf.value>today){error.value='请选择有效的统计日期。';return}
  busy.value=true
  const params=new URLSearchParams({as_of:asOf.value})
  if(useVersion.value&&props.reportDate===asOf.value&&props.reportVersion)params.set('report_version',String(props.reportVersion))
  try{const data=await api<Ledger>('/portfolio/ledger?'+params);if(seq===sequence)ledger.value=data}
  catch(e){if(seq===sequence)error.value=errorText(e)}
  finally{if(seq===sequence)busy.value=false}
}
function selectReport(){if(props.reportDate){asOf.value=props.reportDate;useVersion.value=true;void load()}}
function selectToday(){asOf.value=today;useVersion.value=false;void load()}
async function loadHistory(){
  const seq=++historySequence
  history.value=[];historyError.value='';historyBusy.value=false
  if(!asOf.value||asOf.value>today)return
  historyBusy.value=true
  try{
    const rows=await api<Snapshot[]>('/portfolio/history?limit=200&through='+encodeURIComponent(asOf.value))
    if(seq===historySequence)history.value=rows
  }catch(e){if(seq===historySequence)historyError.value=errorText(e)}
  finally{if(seq===historySequence)historyBusy.value=false}
}
const chartEl=ref<HTMLDivElement>()
let chart:echarts.ECharts|undefined,observer:ResizeObserver|undefined
const points=computed(()=>history.value.map(x=>({date:x.trade_date,value:x.market_value_cny===null || (x.calendar_status && x.calendar_status!=='open')?null:Number(x.market_value_cny)})))
function render(){
  if(!chart)return
  const color=props.dark?'#aab7c8':'#566579'
  chart.setOption({grid:{top:12,bottom:32,left:80,right:18},
    tooltip:{trigger:'axis',renderMode:'richText',valueFormatter:(x:unknown)=>formatFinance('market_value_cny',x)?.text ?? '无数据'},
    xAxis:{type:'category',data:points.value.map(x=>x.date),axisLabel:{color,hideOverlap:true}},
    yAxis:{type:'value',scale:true,axisLabel:{color},splitLine:{lineStyle:{color:props.dark?'#2c394a':'#e4e9ef'}}},
    series:[{name:'归档持仓市值',type:'line',showSymbol:false,connectNulls:false,data:points.value.map(x=>x.value),
      lineStyle:{color:props.dark?'#64b5af':'#236c75'},itemStyle:{color:props.dark?'#64b5af':'#236c75'}}]},true)
  chart.resize()
}
watch([points,()=>props.dark],render,{flush:'post'})
watch(()=>props.marketEpoch,()=>{void load();void loadHistory()})
watch(asOf,()=>void loadHistory())
watch([()=>props.reportDate,()=>props.reportVersion],()=>{if(useVersion.value)selectReport()})
onMounted(()=>{if(chartEl.value){chart=echarts.init(chartEl.value);observer=new ResizeObserver(()=>chart?.resize());observer.observe(chartEl.value)}void load();void loadHistory()})
onBeforeUnmount(()=>{sequence++;historySequence++;observer?.disconnect();chart?.dispose()})
</script>
<template>
  <n-card title="本地交易账本 · 持仓与盈亏" class="panel">
    <template #header-extra><n-button size="small" @click="emit('journal')">交易日志</n-button></template>
    <p class="muted">移动加权平均成本，基于已录入的交易记录。该账本不是证券账户，也不会修改 Dot 保存的历史快照。</p>
    <div class="ledger-tools"><label>统计截至 <input type="date" v-model="asOf" :max="today" @change="useVersion=false;load()"></label><n-button size="small" @click="selectToday">今天</n-button><n-button size="small" :disabled="!reportDate" @click="selectReport">所选日报日期</n-button><n-button size="small" :loading="busy" @click="load">刷新</n-button></div>
    <p v-if="reportDate&&asOf!==reportDate" class="muted">当前统计截至 {{asOf}}，所选日报为 {{reportDate}}。下表只比较同日数据，点击“所选日报日期”核对归档持仓。</p>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="ledger">
      <n-alert v-if="!ledger.ledger_initialized" type="info" :show-icon="false">尚未建立该日期的本地账本，请先录入期初持仓或成交记录。未录入不代表空仓。
        <p>先在交易日志核对已有记录，尤其是统计日之后的成交。已有持仓可逐只录入期初数量和含费单位成本，再记录之后的买卖。已计入期初的成交请勿重复录入。</p>
        <p>下方持仓同步只保存快照，不会导入本地账本。进入表单仅预选日期和类型，核实后再保存。</p>
        <n-button size="small" @click="emit('journal',ledger.as_of)">去录入期初持仓</n-button>
      </n-alert>
      <template v-else>
        <n-alert v-if="ledger.calendar_status!=='open'&&ledger.positions.length" type="warning" :show-icon="false">{{ledger.calendar_status==='closed'?'该日为休市日':'该日的开闭市状态未知'}}，已暂停收盘估值。交易数量和成本按账本保留。</n-alert>
        <div class="ledger-metrics"><div v-for="m in metrics" :key="m.key"><span>{{m.label}}</span><strong><FinanceValue :field="m.key" :value="ledger.totals[m.key]"/></strong></div></div>
        <p class="muted small">估值覆盖 {{ledger.valuation_coverage.priced}} / {{ledger.valuation_coverage.total}} 只 · {{ledger.report_version?'日报 V'+ledger.report_version:'该日无日报'}}。使用当日已核实的未复权收盘价（含补充日线）；缺失或冲突时不计算全部市值及浮动盈亏。</p>
        <div v-if="ledger.positions.length" class="table-scroll"><table><thead><tr><th>证券</th><th>数量</th><th>平均成本</th><th>摊薄成本</th><th>持仓占比</th><th>收盘价</th><th>持仓成本</th><th>市值</th><th>浮动盈亏</th><th>已实现盈亏</th></tr></thead><tbody><tr v-for="p in ledger.positions" :key="p.market+p.code"><td><button class="text-link" @click="emit('stock',p.market,p.code,p.name,p.asset_type)">{{p.name||p.code}}<br>{{p.market}}{{p.code}} · {{p.asset_type==='etf'?'ETF':'股票'}}</button></td><td><FinanceValue field="quantity" :value="p.quantity"/> {{p.asset_type==='etf'?'份':'股'}}</td><td><FinanceValue field="average_cost_cny" :value="p.average_cost_cny"/></td><td><FinanceValue field="net_unit_cost_cny" :value="p.net_unit_cost_cny"/></td><td><FinanceValue field="weight_pct" :value="p.weight_pct"/></td><td><FinanceValue field="price_cny" :row="p" :value="p.close"/><small v-if="p.price_source==='supplement'"> · 补录</small><span v-if="p.price_status==='conflict'" class="muted small">（冲突）</span></td><td><FinanceValue field="cost_cny" :value="p.cost_cny"/></td><td><FinanceValue field="market_value_cny" :value="p.market_value_cny"/></td><td><FinanceValue field="unrealized_pnl_cny" :value="p.unrealized_pnl_cny"/></td><td><FinanceValue field="realized_pnl_cny" :value="p.realized_pnl_cny"/></td></tr></tbody></table></div>
        <div v-else class="empty">已录入记录显示无剩余持仓。</div>
        <p class="muted small">摊薄成本按当前持仓周期扣除已实现盈亏，清仓后重新起算。负成本及零成本不单独推算收益率。</p>
        <h3>集中度与行业分布</h3>
        <template v-if="ledger.exposure.top_one_pct!==null">
          <p>最大单一持仓 <FinanceValue field="top_one_pct" :value="ledger.exposure.top_one_pct"/> · 前三大合计 <FinanceValue field="top_three_pct" :value="ledger.exposure.top_three_pct"/> · 按已估值证券市值，不含现金</p>
          <div class="buckets"><div v-for="group in (['by_type','by_industry'] as const)" :key="group">
            <div v-for="b in ledger.exposure[group]" :key="b.label" class="bucket">
              <span>{{group==='by_type'?(b.label==='etf'?'ETF':'股票'):b.label}}</span>
              <progress :value="Number(b.weight_pct)" max="100"/><strong><FinanceValue field="weight_pct" :value="b.weight_pct"/></strong>
            </div>
          </div></div>
        </template>
        <p v-else class="muted">持仓为空或当日估值不完整，暂不计算权重。</p>
        <h3>当日做 T 复盘 · 净价差 <FinanceValue field="net_spread_cny" :value="ledger.intraday.net_spread_cny"/></h3>
        <p class="muted small">同日同一证券按先后顺序配对，扣除分摊费用。价差不再加到总盈亏。</p>
        <div v-if="ledger.intraday.items.length" class="table-scroll"><table>
          <thead><tr><th>证券</th><th>顺序</th><th>配对数量</th><th>分摊费用</th><th>净价差</th></tr></thead>
          <tbody><tr v-for="p in ledger.intraday.items" :key="p.market+p.code+p.first_side">
            <td>{{p.market}}{{p.code}}</td><td>{{p.first_side==='buy'?'先买后卖':'先卖后买'}}</td>
            <td><FinanceValue field="quantity" :value="p.quantity"/></td><td><FinanceValue field="fee_cny" :value="p.fee_cny"/></td><td><FinanceValue field="net_spread_cny" :value="p.net_spread_cny"/></td>
          </tr></tbody></table></div>
        <p v-else class="muted">所选日期没有可配对成交。</p>
      </template>
      <PositionComparison :day="ledger.as_of" :version="ledger.report_version"/>
      <h3>与当日日报快照核对</h3>
      <p v-if="ledger.archive_comparison.status!=='available'" class="muted">缺少已核实完整快照或本地账本，暂无法核对。</p>
      <div v-else class="table-scroll"><table><thead><tr><th>股票</th><th>本地数量</th><th>Dot 快照数量</th><th>差额</th><th>状态</th></tr></thead><tbody><tr v-for="p in ledger.archive_comparison.rows" :key="p.market+p.code"><td>{{p.market}}{{p.code}}</td><td><FinanceValue field="ledger_quantity" :value="p.ledger_quantity"/></td><td><FinanceValue field="archive_quantity" :value="p.archive_quantity"/></td><td><FinanceValue field="quantity_difference" :value="p.difference"/></td><td><n-tag size="small" :type="p.status==='matched'?'success':'warning'">{{p.status==='matched'?'一致':'有差异'}}</n-tag></td></tr></tbody></table><p v-if="!ledger.archive_comparison.rows.length" class="muted">双方均无剩余持仓。</p></div>
    </template>
  </n-card>
  <PortfolioSync @saved="load" :market-epoch="marketEpoch" :as-of="asOf" />
  <n-card title="Dot 历史持仓快照统计" class="panel">
    <template #header-extra><n-button size="small" :loading="historyBusy" @click="loadHistory">刷新</n-button></template>
    <p class="muted">截至 {{asOf||'所选日期'}} 最近 200 个归档日的最新盘后版本。数值缺失时留空。休市或日历待确认的快照只保留在表格中，不进入走势图。市值变化不代表投资收益率。</p>
    <n-alert v-if="historyError" type="error">{{historyError}}</n-alert>
    <div v-show="points.some(p=>p.value!==null)" ref="chartEl" class="history-chart"></div>
    <div v-if="history.length" class="table-scroll history-table"><table><thead><tr><th>交易日</th><th>版本</th><th>持仓数量</th><th>持仓市值</th><th>浮动盈亏</th><th>日盈亏</th><th>核验</th></tr></thead><tbody><tr v-for="p in [...history].reverse()" :key="p.trade_date"><td>{{p.trade_date}}</td><td>V{{p.version}}</td><td><FinanceValue field="position_count" :value="p.positions"/></td><td><FinanceValue field="market_value_cny" :value="p.market_value_cny"/></td><td><FinanceValue field="unrealized_pnl_cny" :value="p.unrealized_pnl_cny"/></td><td><FinanceValue field="daily_pnl_cny" :value="p.daily_pnl_cny"/></td><td>{{qualityLabels[p.status]||p.status}}<span v-if="p.calendar_status && p.calendar_status!=='open'"> · {{p.calendar_status==='closed'?'休市':'日历待确认'}}，仅存档</span></td></tr></tbody></table></div>
    <div v-else-if="!historyError" class="empty">{{historyBusy?'正在读取快照…':'暂无历史持仓快照'}}</div>
  </n-card>
</template>
<style scoped>
.buckets{display:grid;gap:22px;grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr))}
.bucket{display:grid;grid-template-columns:minmax(64px,1fr) 2fr auto;gap:10px;align-items:center;margin:10px 0}
.bucket span{overflow-wrap:anywhere}.bucket progress{width:100%;accent-color:#218776}

.ledger-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0}.ledger-tools input{background:var(--panel);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:7px}.ledger-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.ledger-metrics>div{border:1px solid var(--border);padding:12px;border-radius:8px}.ledger-metrics span{display:block;color:var(--muted);font-size:12px}.ledger-metrics strong{display:block;font-size:20px;overflow-wrap:anywhere}.history-chart{height:250px;width:100%}.history-table{max-height:480px}@media(max-width:650px){.ledger-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.ledger-metrics strong{font-size:17px}}
</style>
