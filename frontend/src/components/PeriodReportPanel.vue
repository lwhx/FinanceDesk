<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import { ref,computed,onMounted,onBeforeUnmount } from 'vue'
import { NCard,NButton,NAlert,NTag } from 'naive-ui'
import { api } from '../api'
import { beijingToday,errorText } from '../portfolio'
import { fieldValue,labels,qualityLabels } from '../sections'
import { coverageRate,statusLabels,flowLabels,safeUrl,type PeriodReport,type PeriodKind } from '../periodReports'
import MarketChart from './MarketChart.vue'
const props=defineProps<{dark:boolean;defaultDate?:string}>()
const emit=defineEmits<{calendar:[year:number];backfill:[date:string];stock:[market:string,code:string,name:string];report:[date:string,version:number]}>()
const today=beijingToday(),kind=ref<PeriodKind>('week'),anchor=ref(props.defaultDate||today)
const data=ref<PeriodReport|null>(null),busy=ref(false),error=ref('')
const queried=ref(''),horizons=[1,3,5,10,20]
let sequence=0
const valid=computed(()=>!!anchor.value&&anchor.value<=today&&anchor.value>='1990-01-01')
const stale=computed(()=>!!data.value&&queried.value!==kind.value+':'+anchor.value)
const quality=(s:string)=>qualityLabels[s]||statusLabels[s]||s
const chartRows=(section:'indices'|'sectors')=>(data.value?.[section].items||[])
  .filter(x=>x.period_return_pct!==null)
  .map(x=>({name:x.name,pct_change:Number(x.period_return_pct)}))
async function load(){
  if(!valid.value){sequence++;busy.value=false;return}
  const seq=++sequence,key=kind.value+':'+anchor.value
  busy.value=true;error.value='';data.value=null
  try{
    const result=await api<PeriodReport>('/period-reports?'+new URLSearchParams({kind:kind.value,anchor:anchor.value}))
    if(seq===sequence){data.value=result;queried.value=key}
  }catch(e){if(seq===sequence)error.value=errorText(e)}
  finally{if(seq===sequence)busy.value=false}
}
function setKind(v:PeriodKind){kind.value=v;void load()}
function shift(direction:number){
  const d=new Date(anchor.value+'T00:00:00Z')
  if(kind.value==='week')d.setUTCDate(d.getUTCDate()+7*direction)
  else{d.setUTCDate(1);d.setUTCMonth(d.getUTCMonth()+direction)}
  anchor.value=d.toISOString().slice(0,10)
  if(anchor.value>today)anchor.value=today
  void load()
}
function current(){anchor.value=today;void load()}
function download(){
  if(!data.value)return
  const blob=new Blob([JSON.stringify(data.value,null,2)],{type:'application/json'})
  const url=URL.createObjectURL(blob),a=document.createElement('a')
  a.href=url;a.download='financedesk-'+data.value.kind+'-'+data.value.start_date+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
onMounted(()=>void load())
onBeforeUnmount(()=>{sequence++})
</script>
<template>
  <n-card class="panel" title="周报与月报">
    <div class="period-toolbar"><n-button :type="kind==='week'?'primary':'default'" @click="setKind('week')">周报</n-button><n-button :type="kind==='month'?'primary':'default'" @click="setKind('month')">月报</n-button>
      <n-button size="small" @click="shift(-1)" :disabled="busy||!valid">上一期</n-button>
      <label>所在日期 <input type="date" v-model="anchor" :max="today" min="1990-01-01" @change="load"></label>
      <n-button size="small" @click="shift(1)" :disabled="busy||!valid||anchor===today||(data?.end_date??'')>=today">下一期</n-button>
      <n-button size="small" @click="current">本期</n-button>
      <n-button size="small" :loading="busy" :disabled="!valid" @click="load">重新汇总</n-button>
      <n-button size="small" :disabled="!data||stale" @click="download">导出 JSON</n-button>
    </div>
    <p class="muted">基于本地日报、交易日历及账本自动统计，非 AI 新生成报告。日历周期按北京时间周一至周日或自然月；未结束周期显示截至已结束交易时段的汇总。</p>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <n-alert v-if="stale" type="warning">查询条件已改变，请重新汇总。</n-alert>
    <div v-if="busy" class="empty">正在汇总归档数据…</div>
    <template v-if="data">
      <div class="period-heading"><div><h2>{{data.start_date}} — {{data.end_date}}</h2><p class="muted small">截至 {{data.elapsed_through||'暂无已结束时段'}} · {{data.period_finished?'历史周期':'本期进行中'}}</p></div><n-tag :type="data.coverage.complete?'success':'warning'">{{data.coverage.complete?'日报覆盖完整':'日报覆盖不足或未到期'}}</n-tag></div>
      <div class="period-kpis">
        <div><span>归档交易日</span><strong>{{data.coverage.archived_days}} / {{data.coverage.expected_trading_days??'?'}}</strong><small>{{coverageRate(data.coverage.archived_days,data.coverage.expected_trading_days)}} · 已知开市 {{data.coverage.known_trading_days}} 日</small></div>
        <div><span>周期成交额</span><strong><FinanceValue field="period_sum_cny" :value="data.funds.turnover_cny.period_sum_cny"/></strong><small>{{statusLabels[data.funds.turnover_cny.status]}}</small></div>
        <div><span>本地已实现盈亏</span><strong><FinanceValue field="realized_pnl_cny" :value="data.portfolio.ledger.realized_pnl_cny"/></strong><small>按录入交易计算</small></div>
        <div><span>龙虎榜不同股票</span><strong><FinanceValue field="stock_count" :value="data.dragon_tiger.unique_stocks"/></strong><small>覆盖 {{data.dragon_tiger.covered_days}} 日</small></div>
      </div>
      <n-alert v-if="data.coverage.unknown_calendar_dates.length" type="warning" class="coverage-alert">缺失开闭市日历：{{data.coverage.unknown_calendar_dates.join('、')}}。完整周期指标不计算。
        <n-button v-for="y in [...new Set(data.coverage.unknown_calendar_dates.map(d=>Number(d.slice(0,4))))]" :key="y" size="small" @click="emit('calendar',y)">核对 {{y}} 年日历</n-button></n-alert>
      <n-alert v-if="data.coverage.missing_report_dates.length" type="warning" class="coverage-alert">缺少盘后日报，点击日期准备补报
        <n-button v-for="day in data.coverage.missing_report_dates" :key="day" size="small" @click="emit('backfill',day)">{{day}}</n-button></n-alert>
      <n-alert v-if="data.coverage.excluded_reports.length" type="warning" class="coverage-alert">以下归档日期日历未知或已标记休市，排除在周期统计外：{{data.coverage.excluded_reports.map(x=>x.trade_date+' V'+x.version).join('、')}}</n-alert>
    </template>
  </n-card>
  <template v-if="data">
    <div class="charts"><MarketChart :data="chartRows('indices')" :verified="true" title="指数 · 覆盖完整的周期涨跌幅" :dark="dark"/><MarketChart :data="chartRows('sectors')" :verified="true" title="板块 · 覆盖完整的周期涨跌幅" :dark="dark"/></div>
    <n-card v-for="section in (['indices','sectors'] as const)" :key="section" class="panel" :title="section==='indices'?'指数表现':'板块追踪'">
      <p class="muted small">按稳定标识匹配每日涨跌幅并复合计算。完整指标要求全部已确认交易日有有效数据；已覆盖日复合值不代表整个周期。{{data[section].complete_count}} / {{data[section].series_count}} 个序列完整。</p>
      <div v-if="data[section].items.length" class="table-scroll capped"><table><thead><tr><th>名称</th><th>完整周期涨跌幅</th><th>仅覆盖日复合值</th><th>覆盖</th><th>上涨 / 下跌日</th><th>状态</th></tr></thead><tbody>
        <tr v-for="s in data[section].items" :key="s.series_id"><td>{{s.name}}<div class="muted small">{{s.series_id}}</div></td><td><FinanceValue field="period_return_pct" :value="s.period_return_pct"/></td><td><FinanceValue field="observed_return_pct" :value="s.observed_return_pct"/></td><td>{{s.covered_days}} / {{s.expected_days??'?'}}</td><td><FinanceValue field="positive_days" :value="s.positive_days"/> / <FinanceValue field="negative_days" :value="s.negative_days"/></td><td>{{statusLabels[s.status]||s.status}}<div v-if="s.conflict_days.length" class="muted small">冲突 {{s.conflict_days.join('、')}}</div></td></tr>
      </tbody></table></div><div v-else class="empty">暂无含稳定标识且已核实的有效记录。</div><p v-if="data[section].truncated" class="muted small">最多显示 100 个序列。</p>
    </n-card>
    <n-card title="资金与市场情绪" class="panel">
      <div class="table-scroll"><table><thead><tr><th>指标</th><th>完整周期合计</th><th>仅覆盖日合计</th><th>覆盖</th><th>口径 / 状态</th></tr></thead><tbody>
        <tr v-for="key in (['turnover_cny','net_inflow_cny'] as const)" :key="key"><td>{{flowLabels[key]}}</td><td><FinanceValue :field="key" :value="data.funds[key].period_sum_cny"/></td><td><FinanceValue :field="key" :value="data.funds[key].observed_sum_cny"/></td><td>{{data.funds[key].covered_days}} / {{data.funds[key].expected_days??'?'}}</td><td>{{statusLabels[data.funds[key].status]}}<div class="muted small" :title="data.funds[key].scope || undefined">{{fieldValue('market_scope',data.funds[key].scope)||data.funds[key].scope||'—'}} {{data.funds[key].method||''}}</div></td></tr>
      </tbody></table></div>
      <div class="table-scroll capped"><table><thead><tr><th>日期</th><th>成交额</th><th>净流入</th><th>上涨家数</th><th>下跌家数</th><th>涨停家数</th><th>跌停家数</th></tr></thead><tbody>
        <tr v-for="d in data.daily" :key="d.trade_date"><td><button v-if="d.version" class="text-link" @click="emit('report',d.trade_date,d.version)">{{d.trade_date}}</button><span v-else>{{d.trade_date}}</span></td><td><FinanceValue field="turnover_cny" :value="d.funds.turnover_cny"/></td><td><FinanceValue field="net_inflow_cny" :value="d.funds.net_inflow_cny"/></td><td><FinanceValue field="advance_count" :value="d.sentiment.advance_count"/></td><td><FinanceValue field="decline_count" :value="d.sentiment.decline_count"/></td><td><FinanceValue field="limit_up_count" :value="d.sentiment.limit_up_count"/></td><td><FinanceValue field="limit_down_count" :value="d.sentiment.limit_down_count"/></td></tr>
      </tbody></table></div>
      <p class="muted small">仅统计字段口径明确且当日来源声明已核实的数值；净流入按同市场范围、同数据源算法汇总。</p>
    </n-card>
    <n-card title="持仓与本地交易" class="panel">
      <div class="period-kpis"><div><span>首个交易日快照市值</span><strong><FinanceValue field="market_value_cny" :value="data.portfolio.first_snapshot?.market_value_cny"/></strong></div><div><span>最后交易日快照市值</span><strong><FinanceValue field="market_value_cny" :value="data.portfolio.last_snapshot?.market_value_cny"/></strong></div><div><span>完整周期日报持仓行日盈亏合计</span><strong><FinanceValue field="period_snapshot_daily_pnl_cny" :value="data.portfolio.period_snapshot_daily_pnl_cny"/></strong><small>覆盖 {{data.portfolio.daily_pnl_covered_days}} 日</small></div><div><span>本地已实现盈亏</span><strong><FinanceValue field="realized_pnl_cny" :value="data.portfolio.ledger.realized_pnl_cny"/></strong><small>费用 <FinanceValue field="fees_cny" :value="data.portfolio.ledger.fees_cny"/></small></div></div>
      <p class="muted">本地有效记录：买入 <FinanceValue field="buy_count" :value="data.portfolio.ledger.buy_count"/> 笔，卖出 <FinanceValue field="sell_count" :value="data.portfolio.ledger.sell_count"/> 笔，期初 <FinanceValue field="opening_count" :value="data.portfolio.ledger.opening_count"/> 笔。{{data.portfolio.ledger.initialized?'':'未初始化账本。'}} 已覆盖日报持仓行日盈亏 <FinanceValue field="observed_snapshot_daily_pnl_cny" :value="data.portfolio.observed_snapshot_daily_pnl_cny"/>。</p>
      <p class="muted small">快照和本地账本分别统计，不相加；市值变化不是账户收益。快照日盈亏合计仅反映日报持仓行记录，不代表所有已卖出或未录入资产的收益。</p>
    </n-card>
    <n-card title="龙虎榜 · 上榜频次" class="panel">
      <p class="muted">已核实覆盖 {{data.dragon_tiger.covered_days}} / {{data.dragon_tiger.expected_days??'?'}} 日；上榜记录 <FinanceValue field="entry_count" :value="data.dragon_tiger.entry_count"/> 条，股票-交易日组合 <FinanceValue field="stock_day_count" :value="data.dragon_tiger.stock_day_count"/> 个。按股票不同上榜日期计数，多个上榜原因不重复累计天数。</p>
      <div v-if="data.dragon_tiger.items.length" class="table-scroll capped"><table><thead><tr><th>股票</th><th>上榜天数</th><th>记录条数</th><th>日期</th></tr></thead><tbody><tr v-for="s in data.dragon_tiger.items" :key="s.market+s.code"><td><button class="text-link" @click="emit('stock',s.market,s.code,s.name)">{{s.name||s.code}} · {{s.market}}{{s.code}}</button></td><td>{{s.appearance_days}}</td><td><FinanceValue field="entry_count" :value="s.entries"/></td><td>{{s.dates.join('、')}}</td></tr></tbody></table></div><div v-else class="empty">暂无有效上榜记录。</div><p v-if="data.dragon_tiger.truncated" class="muted small">最多显示 50 只股票。</p>
    </n-card>
    <n-card title="观点验证汇总" class="panel">
      <p class="muted small">统计本周期首版日报的观点，价格跟踪截至 {{data.policy.price_followup_through||'—'}}，可延伸至周期结束后。只评分事前明确无条件方向；不是交易胜率。</p>
      <div v-for="typ in ['watch','research']" :key="typ"><h3>{{typ==='watch'?'明日观察':'个股研究'}}</h3><div v-if="data.observations[typ]" class="table-scroll"><table><thead><tr><th>周期</th><th>原始条目</th><th>已统计</th><th>缺数据 / 未到期</th><th>一致 / 相反 / 持平</th><th>仅价格</th><th>方向一致率</th></tr></thead><tbody><tr v-for="h in horizons" :key="h"><td>{{h}}日</td><td>{{data.observations[typ][String(h)].total}}</td><td>{{data.observations[typ][String(h)].evaluated}}</td><td>{{data.observations[typ][String(h)].missing}} / {{data.observations[typ][String(h)].not_due}}</td><td>{{data.observations[typ][String(h)].match}} / {{data.observations[typ][String(h)].opposite}} / {{data.observations[typ][String(h)].flat}}</td><td>{{data.observations[typ][String(h)].not_scored}}</td><td><FinanceValue field="hit_rate_pct" :value="data.observations[typ][String(h)].hit_rate_pct"/></td></tr></tbody></table></div><div v-else class="empty">暂无统计</div></div>
    </n-card>
    <n-card v-for="section in ['news','announcements','risk_alerts','market_events']" :key="section" class="panel" :title="labels[section]||section">
      <p class="muted small">归档条目 {{data.events[section].archived_items}} 条（含不同日报重复事件，非去重事件数）。按最近归档日展示最多 30 条，保留各自核验状态。</p>
      <div v-if="data.events[section].items.length" class="event-list"><article v-for="item in data.events[section].items" :key="item.report_date+':'+item.row_index"><div class="event-head"><strong>{{item.title||'原始归档条目'}}</strong><n-tag size="small">{{quality(item.quality)}}</n-tag></div><p v-if="item.summary">{{item.summary}}</p><div class="event-head muted small"><span>{{item.report_date}} · V{{item.version}} {{fieldValue('published_at',item.published_at)||item.published_at||''}}</span><button v-if="item.market&&item.code" class="text-link" @click="emit('stock',item.market,item.code,'')">{{item.market}}{{item.code}}</button><button class="text-link" @click="emit('report',item.report_date,item.version)">原始日报</button><a v-if="safeUrl(item.url)" :href="safeUrl(item.url)" rel="noopener noreferrer" target="_blank">查看来源</a></div></article></div><div v-else class="empty">暂无归档条目；请结合数据覆盖状态判断。</div>
    </n-card>
    <n-card title="每日结论与数据覆盖" class="panel">
      <div v-for="d in data.daily" :key="d.trade_date" class="daily-note"><div class="event-head"><button v-if="d.version" class="text-link" @click="emit('report',d.trade_date,d.version)">{{d.trade_date}} · V{{d.version}}</button><strong v-else>{{d.trade_date}}</strong><n-tag size="small">{{quality(d.conclusion_quality)}}</n-tag></div><p>{{d.conclusion||'无归档结论'}}</p></div>
      <div v-if="!data.daily.length" class="empty">暂无已确认交易日。</div>
      <div class="table-scroll"><table><thead><tr><th>模块</th><th>已核实</th><th>部分</th><th>未核实</th><th>待获取</th><th>失败</th><th>不适用</th><th>缺日报</th></tr></thead><tbody><tr v-for="(q,s) in data.quality" :key="s"><td>{{labels[s]||s}}</td><td>{{q.verified}}</td><td>{{q.partial}}</td><td>{{q.unverified}}</td><td>{{q.pending}}</td><td>{{q.failed}}</td><td>{{q.not_applicable}}</td><td>{{q.report_missing}}</td></tr></tbody></table></div>
      <p class="muted small">汇总使用当前最新日报版本，后续补更可改变结果；观点样本始终为首版。导出 JSON 可保存本次统计结果。未核实与缺失不等于零。</p>
    </n-card>
  </template>
</template>
<style scoped>
.period-toolbar,.event-head{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.period-toolbar input{color:var(--text);background:var(--panel);border:1px solid var(--border);padding:7px;border-radius:6px}.period-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.period-heading h2{font-size:19px;margin:6px 0}.period-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:10px 0}.period-kpis>div{background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:12px;min-width:0}.period-kpis span,.period-kpis small{display:block;font-size:12px;color:var(--muted)}.period-kpis strong{display:block;font-size:21px;overflow-wrap:anywhere;margin:5px 0}.coverage-alert{margin-top:8px}.capped{max-height:440px;margin:10px 0}.event-list{max-height:600px;overflow:auto}.event-list article,.daily-note{border-bottom:1px solid var(--border);padding:12px 0}.event-list p,.daily-note p{margin:6px 0;white-space:pre-wrap;overflow-wrap:anywhere}.event-head strong{overflow-wrap:anywhere}@media(max-width:750px){.period-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.period-kpis strong{font-size:17px}}
</style>
