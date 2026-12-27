<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import { ref,computed,onMounted,onBeforeUnmount } from 'vue'
import { NCard,NButton,NAlert } from 'naive-ui'
import { api } from '../api'
import { fieldValue } from '../sections'
import BacktestPortfolio from "./BacktestPortfolio.vue"
import { strategyLabels,csvHeader,errorMessage,reasonLabels,type Dataset,type RunRecord,type Page,type RunParameters,type RunEnvelope } from '../backtest'
import BacktestChart from './BacktestChart.vue'
const props=defineProps<{dark:boolean}>()
const emit=defineEmits<{governance:[];stock:[market:string,code:string,name:string]}>()
const datasets=ref<Dataset[]>([]),history=ref<RunRecord[]>([]),datasetPage=ref(0),historyPage=ref(0)
const datasetMore=ref(false),historyMore=ref(false),selected=ref<Dataset|null>(null),result=ref<RunEnvelope|null>(null)
const busy=ref(false),listBusy=ref(false),error=ref(''),notice=ref(''),disposed=ref(false)
const market=ref('SZ'),code=ref(''),name=ref(''),source=ref(''),basis=ref('unadjusted'),attested=ref(false),format=ref<'csv'|'json'>('csv')
const file=ref<File|null>(null),fileEl=ref<HTMLInputElement>()
const params=ref<Omit<RunParameters,'dataset_id'>>({strategy:'sma',start_date:'',end_date:'',fast_window:5,slow_window:20,
 initial_cash_cny:'100000',allocation_pct:'100',commission_bps:'3',minimum_commission_cny:'5',sell_tax_bps:'5',transfer_bps:'0.1',slippage_bps:'5'})
const detailPage=ref(0),detailMode=ref<'fills'|'blocked'|'equity'>('fills'),size=30,listSize=30
const resultCount=computed(()=>{const r=result.value?.result;if(!r)return 0;return detailMode.value==='fills'?r.fills.length:detailMode.value==='blocked'?r.blocked_orders.length:r.equity.length})
const range=computed(()=>[detailPage.value*size,(detailPage.value+1)*size] as const)
const valid=computed(()=>!!selected.value&&params.value.start_date>=selected.value.start_date&&params.value.end_date<=selected.value.end_date&&
 params.value.start_date<params.value.end_date&&(params.value.strategy==='buy_hold'||(Number.isInteger(params.value.fast_window)&&Number.isInteger(params.value.slow_window)&&
 params.value.fast_window>=2&&params.value.fast_window<=120&&params.value.slow_window<=250&&params.value.fast_window<params.value.slow_window)))
const importReady=computed(()=>!!file.value&&attested.value&&(format.value==='json'||(/^[0-9]{6}$/.test(code.value)&&!!source.value.trim())))
function choose(d:Dataset){selected.value=d;params.value.start_date=d.start_date;params.value.end_date=d.end_date}
function selectFile(e:Event){file.value=(e.target as HTMLInputElement).files?.[0]||null}
function switchFormat(v:'csv'|'json'){format.value=v;file.value=null;attested.value=false;if(fileEl.value)fileEl.value.value=''}
async function refresh(){
 listBusy.value=true
 try{
  const [d,h]=await Promise.all([api<Page<Dataset>>('/backtests/datasets?limit='+listSize+'&offset='+datasetPage.value*listSize),
   api<Page<RunRecord>>('/backtests/runs?limit='+listSize+'&offset='+historyPage.value*listSize)])
  if(disposed.value)return
  datasets.value=d.items;datasetMore.value=d.has_more;history.value=h.items;historyMore.value=h.has_more
  if(!selected.value&&d.items.length)choose(d.items[0])
 }catch(e){if(!disposed.value)error.value=errorMessage(e)}finally{listBusy.value=false}
}
async function upload(){
 if(!importReady.value||busy.value||!file.value)return
 const f=file.value
 if(f.size>2500000){error.value='文件过大，请拆分为独立连续区间（上限 2.5 MB）。';return}
 busy.value=true;error.value='';notice.value=''
 try{
  const text=await f.text()
  const body=format.value==='json'?JSON.parse(text.replace(/^\uFEFF/,'')):{market:market.value,code:code.value,name:name.value,source:source.value,
   signal_basis:basis.value,corporate_actions:'none_confirmed',security_type:'ordinary_a_share',csv_text:text}
  const r=await api<{status:string;dataset:Dataset}>('/backtests/datasets'+(format.value==='csv'?'/csv':''),body)
  if(disposed.value)return
  choose(r.dataset);notice.value=r.status==='duplicate'?'相同数据集已存在，未重复存储。':'数据集已导入。'
  file.value=null;attested.value=false;if(fileEl.value)fileEl.value.value='';datasetPage.value=0;await refresh()
 }catch(e){error.value=errorMessage(e)}finally{busy.value=false}
}
async function run(){
 if(!valid.value||busy.value||!selected.value)return
 busy.value=true;error.value='';notice.value='';result.value=null;detailPage.value=0
 try{
  const r=await api<RunEnvelope>('/backtests/runs',{...params.value,...(params.value.strategy==='buy_hold'?{fast_window:5,slow_window:20}:{}),dataset_id:selected.value.id})
  if(disposed.value)return
  result.value=r;notice.value=r.status==='duplicate'?'已读取相同参数的历史回测。':'回测已完成并保存。';historyPage.value=0;await refresh()
 }catch(e){error.value=errorMessage(e)}finally{busy.value=false}
}
async function openRun(id:string){
 if(busy.value)return
 busy.value=true;error.value='';notice.value='';result.value=null;detailPage.value=0
 try{const r=await api<RunEnvelope>('/backtests/runs/'+id);if(!disposed.value)result.value=r}
 catch(e){error.value=errorMessage(e)}finally{busy.value=false}
}
function download(text:string,filename:string,type:string){
 const blob=new Blob([text],{type}),url=URL.createObjectURL(blob),a=document.createElement('a')
 a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
function exportResult(){if(result.value)download(JSON.stringify(result.value,null,2),'backtest-'+result.value.id.slice(0,12)+'.json','application/json')}
function changeMode(mode:'fills'|'blocked'|'equity'){detailMode.value=mode;detailPage.value=0}
onMounted(()=>void refresh())
onBeforeUnmount(()=>{disposed.value=true})
</script>
<template>
  <n-alert type="info" :show-icon="false">仅本地模拟，支持普通沪深 A 股的三种策略和组合分析。需导入连续交易日的行情、开盘可成交状态和明确价格口径；只接受经确认无公司行为的区间。不连接券商、不调用行情 API。</n-alert>
  <n-alert v-if="error" type="error" closable @close="error=''">{{error}}</n-alert><n-alert v-if="notice" type="success" closable @close="notice=''">{{notice}}</n-alert>
  <n-card title="历史行情数据集" class="panel">
    <details :open="!selected">
      <summary>回测数据准备 · {{selected?'已选择数据集':importReady?'可提交校验':'请先准备数据集'}}</summary>
      <ol>
        <li>核对缺失交易日、价格冲突和复权口径。 <n-button size="small" @click="emit('governance')">检查历史行情</n-button></li>
        <li>导入独立数据集。补充日线不会自动成为回测输入。{{file?'当前文件 '+file.name:'请选择 CSV 或 JSON'}}，核对来源和单位后再确认。</li>
        <li>{{selected?'已选区间 '+selected.start_date+' 至 '+selected.end_date:'请选择通过校验的数据集'}}。{{valid?'参数范围已就绪，运行前请复核交易成本。':'请检查回测日期和策略窗口。'}}</li>
      </ol>
    </details>
    <div class="bt-tools"><n-button size="small" :type="format==='csv'?'primary':'default'" @click="switchFormat('csv')">CSV 导入</n-button><n-button size="small" :type="format==='json'?'primary':'default'" @click="switchFormat('json')">JSON 导入</n-button><n-button size="small" @click="download(csvHeader+'\n','backtest-template.csv','text/csv;charset=utf-8')">CSV 表头模板</n-button></div>
    <form class="bt-form" @submit.prevent="upload">
      <template v-if="format==='csv'"><label>市场<select v-model="market"><option>SH</option><option>SZ</option></select></label><label>六位股票代码<input v-model.trim="code" maxlength="6" required></label><label>名称<input v-model.trim="name" maxlength="150"></label><label>数据来源<input v-model.trim="source" maxlength="200" required></label><label>信号价格<select v-model="basis"><option value="unadjusted">未复权</option><option value="adjusted">同口径复权序列</option></select></label></template>
      <label class="wide">行情文件<input ref="fileEl" type="file" :accept="format==='csv'?'.csv,text/csv':'.json,application/json'" @change="selectFile" required></label>
      <label class="wide check"><input type="checkbox" v-model="attested">我已核对数据来源、交易日和区间内无分红送转等公司行为；开盘/收盘/涨跌停价均为实际未复权价格。</label>
      <p class="muted small wide">最多 5000 个交易日。显式停牌行无价格；不能用遗漏日期代替停牌。CSV 必须包含指定表头，JSON 须包含证券、来源、口径、公司行为声明及 bars。完整字段见 docs/BACKTEST.md。</p>
      <div class="wide"><n-button type="primary" attr-type="submit" :loading="busy" :disabled="!importReady">校验并导入</n-button></div>
    </form>
    <div v-if="datasets.length" class="table-scroll capped"><table><thead><tr><th>证券</th><th>数据区间</th><th>记录数</th><th>来源 / 信号价格</th><th>选择</th></tr></thead><tbody><tr v-for="d in datasets" :key="d.id"><td>{{d.name||d.code}} · {{d.market}}{{d.code}}</td><td>{{d.start_date}} 至 {{d.end_date}}</td><td><FinanceValue field="bar_count" :value="d.bar_count"/></td><td>{{d.source}}<div class="muted small">{{fieldValue('signal_basis', d.signal_basis) || d.signal_basis}} · {{d.id.slice(0,12)}}</div></td><td><n-button size="tiny" :type="selected?.id===d.id?'primary':'default'" @click="choose(d)">{{selected?.id===d.id?'已选择':'选择'}}</n-button></td></tr></tbody></table></div>
    <div v-else class="empty">暂无行情数据集</div><div class="pager"><n-button size="small" :disabled="datasetPage===0||listBusy" @click="datasetPage--;refresh()">上一页</n-button><span>第 {{datasetPage+1}} 页</span><n-button size="small" :disabled="!datasetMore||listBusy" @click="datasetPage++;refresh()">下一页</n-button></div>
  </n-card>
  <n-card title="策略参数" class="panel">
    <p class="muted" v-if="selected">当前数据集：{{selected.name||selected.code}} · {{selected.market}}{{selected.code}} · {{selected.id.slice(0,12)}}</p><p v-else class="muted">请先导入并选择数据集。</p>
    <form class="bt-form" @submit.prevent="run">
      <label class="wide">策略<select v-model="params.strategy"><option v-for="(label,key) in strategyLabels" :key="key" :value="key">{{label}}</option></select></label>
      <label>开始日期<input type="date" v-model="params.start_date" :min="selected?.start_date" :max="selected?.end_date" required></label><label>结束日期<input type="date" v-model="params.end_date" :min="selected?.start_date" :max="selected?.end_date" required></label>
      <template v-if="params.strategy!=='buy_hold'"><label>{{params.strategy==='sma'?'快均线':'退出窗口'}}（日）<input type="number" v-model.number="params.fast_window" min="2" max="120" step="1" required></label><label>{{params.strategy==='sma'?'慢均线':'突破窗口'}}（日）<input type="number" v-model.number="params.slow_window" min="3" max="250" step="1" required></label></template>
      <label>初始资金（元）<input v-model="params.initial_cash_cny" inputmode="decimal" required></label><label>现金使用比例（%）<input v-model="params.allocation_pct" inputmode="decimal" required></label>
      <label>佣金（bp）<input v-model="params.commission_bps" inputmode="decimal" required></label><label>最低佣金（元）<input v-model="params.minimum_commission_cny" inputmode="decimal" required></label><label>卖出税费（bp）<input v-model="params.sell_tax_bps" inputmode="decimal" required></label><label>过户费（bp）<input v-model="params.transfer_bps" inputmode="decimal" required></label><label>模拟滑点（bp）<input v-model="params.slippage_bps" inputmode="decimal" required></label>
      <p class="muted small wide"><template v-if="params.strategy==='sma'">快线高于慢线时买入，快线不高于慢线时卖出。</template><template v-else-if="params.strategy==='breakout'">收盘价严格突破此前长窗口最高收盘价时买入，跌破此前短窗口最低收盘价时卖出。</template><template v-else>首次有效收盘后发出买入信号，成交后持有至期末。</template>仅在次一交易日开盘尝试成交，失败取消，后续收盘重新判断。费率为可调模拟参数，1 bp = 0.01%。</p>
      <div class="wide"><n-button type="primary" attr-type="submit" :loading="busy" :disabled="!valid">运行并保存回测</n-button></div>
    </form>
  </n-card>
  <template v-if="result">
    <n-card title="回测结果" class="panel"><template #header-extra><n-button size="small" @click="exportResult">导出 JSON</n-button></template>
      <p><button class="text-link" @click="emit('stock',result.result.dataset.market,result.result.dataset.code,result.result.dataset.name)">{{result.result.dataset.name||result.result.dataset.code}} · {{result.result.dataset.market}}{{result.result.dataset.code}}</button> · {{result.result.parameters.start_date}} 至 {{result.result.parameters.end_date}}</p>
      <p class="muted small">数据集 {{result.result.parameters.dataset_id.slice(0,12)}} · 引擎 {{result.result.engine_version}} · {{strategyLabels[result.result.parameters.strategy||'sma']}} <span v-if="result.result.parameters.strategy!=='buy_hold'"> · {{result.result.parameters.fast_window}} / {{result.result.parameters.slow_window}} 日</span></p>
      <div class="bt-kpis"><div><span>模拟总收益率</span><strong><FinanceValue field="total_return_pct" :value="result.result.metrics.total_return_pct"/></strong></div><div><span>最大收盘回撤</span><strong><FinanceValue field="max_drawdown_pct" :value="result.result.metrics.max_drawdown_pct"/></strong></div><div><span>期末权益</span><strong><FinanceValue field="ending_equity_cny" :value="result.result.metrics.ending_equity_cny"/></strong></div><div><span>已平仓胜率</span><strong><FinanceValue field="win_rate_pct" :value="result.result.metrics.win_rate_pct"/></strong></div><div><span>已实现盈亏</span><strong><FinanceValue field="realized_pnl_cny" :value="result.result.metrics.realized_pnl_cny"/></strong></div><div><span>未实现盈亏</span><strong><FinanceValue field="unrealized_pnl_cny" :value="result.result.metrics.unrealized_pnl_cny"/></strong></div><div><span>累计费用</span><strong><FinanceValue field="total_fees_cny" :value="result.result.metrics.total_fees_cny"/></strong></div><div><span>期末持仓（股）</span><strong><FinanceValue field="ending_quantity" :value="result.result.metrics.ending_quantity"/></strong></div></div>
      <p class="muted small">成交 <FinanceValue field="fill_count" :value="result.result.metrics.fill_count"/> 笔；平仓 <FinanceValue field="closed_trades" :value="result.result.metrics.closed_trades"/> 次（赢 <FinanceValue field="winning_trades" :value="result.result.metrics.winning_trades"/> / 亏 <FinanceValue field="losing_trades" :value="result.result.metrics.losing_trades"/> / 平 <FinanceValue field="flat_trades" :value="result.result.metrics.flat_trades"/>）；未成交 <FinanceValue field="blocked_count" :value="result.result.metrics.blocked_count"/> 次；期末未执行信号 {{fieldValue('side', result.result.metrics.unexecuted_final_signal) || result.result.metrics.unexecuted_final_signal || '无'}}。</p>
      <p class="muted small">期末按收盘市值计价，不强制卖出；最大回撤按每日收盘权益计算，不含盘中回撤。开盘成交为基于导入标记的假设，不模拟盘口队列、实际流动性及分红送转，结果不等同真实交易。</p>
    </n-card>
    <div class="charts"><BacktestChart :data="result.result.equity" mode="equity" :dark="props.dark"/><BacktestChart :data="result.result.equity" mode="drawdown" :dark="props.dark"/></div>
    <n-card title="回测明细" class="panel">
      <div class="bt-tools"><n-button size="small" :type="detailMode==='fills'?'primary':'default'" @click="changeMode('fills')">成交</n-button><n-button size="small" :type="detailMode==='blocked'?'primary':'default'" @click="changeMode('blocked')">未成交</n-button><n-button size="small" :type="detailMode==='equity'?'primary':'default'" @click="changeMode('equity')">每日权益</n-button></div>
      <div v-if="detailMode==='fills'" class="table-scroll"><table><thead><tr><th>信号日期</th><th>成交日期</th><th>方向</th><th>股数</th><th>成交价</th><th>费用</th><th>已实现盈亏</th><th>现金余额</th></tr></thead><tbody><tr v-for="r in result.result.fills.slice(...range)" :key="r.trade_date"><td>{{r.signal_date}}</td><td>{{r.trade_date}}</td><td>{{r.side==='buy'?'买入':'卖出'}}</td><td><FinanceValue field="quantity" :value="r.quantity"/></td><td><FinanceValue field="price_cny" :value="r.price_cny"/></td><td><FinanceValue field="fee_cny" :value="r.fee_cny"/></td><td><FinanceValue field="realized_pnl_cny" :value="r.realized_pnl_cny"/></td><td><FinanceValue field="cash_cny" :value="r.cash_cny"/></td></tr></tbody></table></div>
      <div v-else-if="detailMode==='blocked'" class="table-scroll"><table><thead><tr><th>信号日期</th><th>尝试日期</th><th>方向</th><th>未成交原因</th></tr></thead><tbody><tr v-for="r in result.result.blocked_orders.slice(...range)" :key="r.trade_date"><td>{{r.signal_date}}</td><td>{{r.trade_date}}</td><td>{{r.side==='buy'?'买入':'卖出'}}</td><td>{{reasonLabels[r.reason]||r.reason}}</td></tr></tbody></table></div>
      <div v-else class="table-scroll"><table><thead><tr><th>日期</th><th>权益</th><th>现金</th><th>市值</th><th>数量</th><th>回撤</th><th>价格状态</th><th>快 / 慢均线</th></tr></thead><tbody><tr v-for="r in result.result.equity.slice(...range)" :key="r.trade_date"><td>{{r.trade_date}}</td><td><FinanceValue field="equity_cny" :value="r.equity_cny"/></td><td><FinanceValue field="cash_cny" :value="r.cash_cny"/></td><td><FinanceValue field="market_value_cny" :value="r.market_value_cny"/></td><td><FinanceValue field="quantity" :value="r.quantity"/></td><td><FinanceValue field="drawdown_pct" :value="r.drawdown_pct"/></td><td>{{r.mark_status==='carried_suspension'?'停牌沿用上次收盘':'当日收盘'}}</td><td><FinanceValue field="price" :value="r.fast_ma"/> / <FinanceValue field="price" :value="r.slow_ma"/></td></tr></tbody></table></div>
      <div v-if="!resultCount" class="empty">暂无对应记录</div><div class="pager"><n-button size="small" :disabled="detailPage===0" @click="detailPage--">上一页</n-button><span>第 {{detailPage+1}} 页 · 共 {{resultCount}} 条</span><n-button size="small" :disabled="(detailPage+1)*size>=resultCount" @click="detailPage++">下一页</n-button></div>
    </n-card>
  </template>
  <BacktestPortfolio :runs="history" :dark="props.dark"/>
  <n-card title="历史回测" class="panel"><template #header-extra><n-button size="small" :loading="listBusy" @click="refresh">刷新</n-button></template>
    <div v-if="history.length" class="table-scroll capped"><table><thead><tr><th>证券</th><th>区间</th><th>引擎版本</th><th>结果编号</th><th>操作</th></tr></thead><tbody><tr v-for="r in history" :key="r.id"><td>{{r.name||r.code}} · {{r.market}}{{r.code}}</td><td>{{r.start_date}} 至 {{r.end_date}}</td><td>{{r.strategy}}</td><td>{{r.id.slice(0,12)}}</td><td><n-button size="tiny" :disabled="busy" @click="openRun(r.id)">查看</n-button></td></tr></tbody></table></div><div v-else class="empty">暂无回测记录</div><div class="pager"><n-button size="small" :disabled="historyPage===0||listBusy" @click="historyPage--;refresh()">上一页</n-button><span>第 {{historyPage+1}} 页</span><n-button size="small" :disabled="!historyMore||listBusy" @click="historyPage++;refresh()">下一页</n-button></div>
  </n-card>
</template>
<style scoped>
.bt-tools{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 12px}.bt-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.bt-form label{display:flex;flex-direction:column;gap:5px;font-size:12px;min-width:0}.bt-form input,.bt-form select{background:var(--panel);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:8px;min-width:0;max-width:100%}.bt-form .wide{grid-column:1/-1}.bt-form .check{flex-direction:row;align-items:flex-start}.bt-form .check input{flex-shrink:0}.bt-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}.bt-kpis>div{border:1px solid var(--border);background:var(--bg);padding:12px;border-radius:8px;min-width:0}.bt-kpis span{display:block;font-size:12px;color:var(--muted)}.bt-kpis strong{display:block;font-size:22px;margin-top:5px;overflow-wrap:anywhere}.capped{max-height:420px;margin-top:14px}@media(max-width:700px){.bt-form,.bt-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.bt-kpis strong{font-size:17px}}
</style>
