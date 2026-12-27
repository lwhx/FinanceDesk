<script setup lang="ts">
import { stamp } from '../time'
import FinanceValue from './FinanceValue.vue'
import { ref,computed,watch,onMounted,onBeforeUnmount } from 'vue'
import { NCard,NButton,NAlert,NTag,NInput } from 'naive-ui'
import { api } from '../api'
import SessionTabs from './SessionTabs.vue'
import { sessionInfo, type MarketSession } from '../marketSessions'
import { beijingToday } from '../portfolio'
import { qualityLabels } from '../sections'
import { directionLabels,timingLabels,horizonLabels,scoreLabels,scoreReasonLabels,minusDays,type Verification,type HorizonResult,type Observation } from '../observations'
const props=defineProps<{fixedDate?:string;defaultDate?:string;session:MarketSession}>()
const selected=ref(props.session)
function changeSession(id:MarketSession){selected.value=id;void load(true)}
const emit=defineEmits<{governance:[];stock:[market:string,code:string,name:string];report:[date:string,version:number,session:MarketSession];history:[]}>()
const today=beijingToday(),start=ref(props.fixedDate||minusDays(props.defaultDate||today,29)),end=ref(props.fixedDate||props.defaultDate||today),asOf=ref(today)
const kind=ref<'watch'|'research'>('watch'),market=ref('SZ'),code=ref(''),page=ref(0)
const data=ref<Verification|null>(null),error=ref(''),busy=ref(false)
const limit=30,horizons=[1,3,5,10,20]
let sequence=0
const rangeValid=computed(()=>!!start.value&&!!end.value&&!!asOf.value&&start.value<=end.value&&end.value<=asOf.value&&asOf.value<=today&&
  (Date.parse(end.value)-Date.parse(start.value))/86400000<=30&&(!code.value.trim()||/^[0-9]{6}$/.test(code.value.trim())))
const activeQuery=ref('')
function queryKey(){return JSON.stringify([selected.value,start.value,end.value,asOf.value,kind.value,market.value,code.value.trim()])}
const stale=computed(()=>!!data.value&&activeQuery.value!==queryKey())
const errorLabels:Record<string,string>={invalid_observation_range:'请选择有效日期范围（最多连续 31 个自然日，截至日期不能早于观点日期）。',invalid_symbol:'请输入正确市场和六位股票代码。',invalid_observation_kind:'未知观点类型。'}
async function load(reset=false){
  if(reset)page.value=0
  if(!rangeValid.value||props.fixedDate===''){sequence++;busy.value=false;data.value=null;return}
  const seq=++sequence,requestedKey=queryKey();busy.value=true;error.value='';data.value=null
  const q=new URLSearchParams({report_type:selected.value,start_date:start.value,end_date:end.value,as_of:asOf.value,kind:kind.value,limit:String(limit),offset:String(page.value*limit)})
  if(code.value.trim()){q.set('market',market.value);q.set('code',code.value.trim())}
  try{const result=await api<Verification>('/observations/verify?'+q);if(seq===sequence){data.value=result;activeQuery.value=requestedKey}}
  catch(e){if(seq===sequence){const msg=e instanceof Error?e.message:'查询失败';error.value=errorLabels[msg]||msg}}
  finally{if(seq===sequence)busy.value=false}
}
watch(()=>props.fixedDate,(value)=>{if(value){start.value=value;end.value=value;kind.value='watch';code.value='';if(asOf.value<value)asOf.value=today;void load(true)}else if(value===''){sequence++;busy.value=false;data.value=null}})
onMounted(()=>void load(true))
onBeforeUnmount(()=>{sequence++})
const checkLabels:Record<string,string>={waiting:'等待触发',triggered:'已触发',cancelled:'触发前失效',expired:'到期未触发',unsupported:'缺少可验证的结构化条件',not_prospective:'非事前归档',price_missing:'缺日线',price_conflict:'价格冲突',calendar_missing:'缺少日历',calendar_closed:'报告日已改为休市'}
function detail(result:HorizonResult){
  if(result.direction_result)return scoreLabels[result.direction_result]
  if(result.status==='evaluated')return scoreReasonLabels[result.score_reason||'']||'仅价格表现'
  return horizonLabels[result.status]||result.status
}
function showStock(row:Observation){if(row.market&&row.code)emit('stock',row.market,row.code,row.name)}
</script>
<template>
  <SessionTabs v-if="fixedDate===undefined" :active="selected" @select="changeSession"/>
  <n-card :title="fixedDate===undefined?'历史观点验证':'明日观察 · 后续表现'" class="panel">
    <template #header-extra><n-button v-if="fixedDate!==undefined" size="small" @click="emit('history')">历史观点验证</n-button></template>
    <p class="muted">取{{sessionInfo(selected).title}}首版观点，用正式盘后归档或核实补充的未复权收盘价，统计报告日收盘至后续第 1、3、5、10、20 个交易日的价格变化。缺少收盘价时不使用盘中报价代替。</p>
    <form v-if="fixedDate!==''" class="verify-form" @submit.prevent="load(true)">
      <template v-if="fixedDate===undefined">
        <label>观点类型<select v-model="kind"><option value="watch">明日观察</option><option value="research">个股研究</option></select></label>
        <label>开始日期<input type="date" v-model="start" :max="today" required></label>
        <label>结束日期<input type="date" v-model="end" :max="today" required></label>
      </template>
      <label>验证截至日期<input type="date" v-model="asOf" :min="end" :max="today" required></label>
      <template v-if="fixedDate===undefined"><label>市场<select v-model="market"><option>SH</option><option>SZ</option><option>BJ</option></select></label>
      <label>股票代码（可选）<n-input v-model:value="code" maxlength="6" placeholder="全部" clearable/></label></template>
      <n-button type="primary" attr-type="submit" :disabled="!rangeValid" :loading="busy">查询验证</n-button>
    </form>
    <n-alert v-if="!rangeValid&&fixedDate!==''" type="warning" :show-icon="false">日期范围最多 31 个自然日，截至日期不能早于结束日期，股票代码必须为六位数字。</n-alert>
    <n-alert v-if="error" type="error" closable @close="error=''">{{error}}</n-alert>
    <n-alert v-if="stale" type="warning" :show-icon="false">查询条件已改变，以下暂为上次查询结果。</n-alert>
    <template v-if="data">
      <div class="verify-kpis"><div><span>首版日报</span><strong>{{data.report_count}}</strong></div><div><span>原始观点条目</span><strong>{{data.total}}</strong></div><div><span>次日已取得价格</span><strong>{{data.summary['1'].evaluated}}</strong></div><div><span>次日方向一致率</span><strong><FinanceValue field="hit_rate_pct" :value="data.summary['1'].hit_rate_pct"/></strong></div></div>
      <p class="muted small">{{data.start_date}} 至 {{data.end_date}} · 验证截至 {{data.effective_as_of}}（北京时间） · 按观点条目计数，价格使用当前最新归档版本。</p>
      <div class="table-scroll"><table><thead><tr><th>周期</th><th>已统计</th><th>未到期</th><th>缺数据</th><th>不适用</th><th>一致 / 相反 / 持平</th><th>仅价格统计</th><th>方向一致率</th></tr></thead><tbody>
        <tr v-for="h in data.horizons" :key="h"><td>{{h}} 日</td><td>{{data.summary[String(h)].evaluated}}</td><td>{{data.summary[String(h)].not_due}}</td><td>{{data.summary[String(h)].missing}}</td><td>{{data.summary[String(h)].unsupported}}</td><td>{{data.summary[String(h)].match}} / {{data.summary[String(h)].opposite}} / {{data.summary[String(h)].flat}}</td><td>{{data.summary[String(h)].not_scored}}</td><td><FinanceValue field="hit_rate_pct" :value="data.summary[String(h)].hit_rate_pct"/></td></tr>
      </tbody></table></div>
      <p class="muted small">方向一致率 = 一致 /（一致 + 相反），持平不计入分母。仅在{{sessionInfo(selected).cutoff}} 前生成并入库、明确涨跌方向且声明无条件的观点参与。条件观点在下方单独统计，补录和方向不明的观点只展示价格。</p>
    </template>
  </n-card>
  <n-card v-if="data && !stale" title="观点验证准备" class="panel" size="small">
    <ol>
      <li>当前范围 {{data.report_count}} 份报告，{{data.total}} 条观点。请核对证券代码、方向、归档时间和验证周期。</li>
      <li>缺少结构化条件 {{data.condition_counts.unsupported||0}} 条。条件观点请在新稿中填写真实触发规则，历史原文保持不变。
        <details><summary>查看 condition 格式示例</summary><code>{"field":"close","op":"gte","price":"12.30","within_days":5}</code> · 仅示例，支持 gte 或 lte，周期 1 至 20 个交易日。</details>
      </li>
      <li>条件缺日历 {{data.condition_counts.calendar_missing||0}} 条，缺日线 {{data.condition_counts.price_missing||0}} 条，价格冲突 {{data.condition_counts.price_conflict||0}} 条。补齐后请重新查询。</li>
    </ol>
    <n-button size="small" @click="emit('governance')">前往数据治理核对行情</n-button>
  </n-card>
  <n-card v-if="data && (data.performance.length || Object.keys(data.condition_counts).length)" title="研究表现 · 按方向与周期" class="panel">
    <div class="item-title"><n-tag v-for="(count,key) in data.condition_counts" :key="key">{{checkLabels[key]||key}} {{count}}</n-tag></div>
    <p class="muted small">条件观点以首次满足阈值的收盘价为新起点。只有准时归档、方向明确且行情完整的样本才参与统计。平均涨跌为标的价格变化。</p>
    <div v-if="data.performance.length" class="table-scroll"><table>
      <thead><tr><th>起点</th><th>方向</th><th>周期</th><th>样本</th><th>一致 / 相反 / 持平</th><th>一致率</th><th>平均涨跌</th></tr></thead>
      <tbody><tr v-for="g in data.performance" :key="g.mode+g.direction+g.horizon">
        <td>{{g.mode==='conditional'?'触发日':'报告日'}}</td><td>{{directionLabels[g.direction]}}</td><td>{{g.horizon}} 日</td><td>{{g.total}}</td>
        <td>{{g.match}} / {{g.opposite}} / {{g.flat}}</td><td><FinanceValue field="hit_rate_pct" :value="g.hit_rate_pct"/></td><td><FinanceValue field="mean_change_pct" :value="g.mean_change_pct"/></td>
      </tr></tbody>
    </table></div>
  </n-card>
  <n-card v-if="data" title="原始观点与后续表现" class="panel">
    <div v-if="data.items.length">
      <article v-for="row in data.items" :key="row.id" class="observation-item">
        <header><div><div class="item-title"><button v-if="row.code&&row.market" class="text-link" @click="showStock(row)">{{row.name||row.code}} · {{row.market}}{{row.code}}</button><strong v-else>{{row.name|| (row.type==='sector'?'板块观察':'事件观察')}}</strong><n-tag size="small">{{directionLabels[row.direction]||row.direction}}</n-tag></div>
          <div class="muted small">{{row.origin_date}} · {{sessionInfo(selected).title}} · 原始 V{{row.origin_version}} · {{qualityLabels[row.origin_quality]||row.origin_quality}}</div></div>
          <div class="item-actions"><n-tag size="small" :type="row.timing==='on_time'?'success':'default'">{{timingLabels[row.timing]||row.timing}}</n-tag><n-button size="tiny" @click="emit('report',row.origin_date,row.origin_version,selected)">原始日报</n-button></div></header>
        <div v-if="row.reason" class="reason">{{row.reason}}</div>
        <div v-if="row.trigger" class="muted small">触发条件：{{row.trigger}}</div><div v-if="row.invalidation" class="muted small">失效条件：{{row.invalidation}}</div>
        <div v-if="row.condition_check" class="rule">
          <strong>条件验证 · {{checkLabels[row.condition_check.status]}}</strong>
          <span v-if="row.condition_check.op"> {{row.condition_check.within_days}} 个交易日内收盘 {{row.condition_check.op==='gte'?'≥':'≤'}} <FinanceValue field="price_cny" :row="row" :value="row.condition_check.price"/></span>
          <span v-if="row.condition_check.cancel_price"> · 失效价 <FinanceValue field="price_cny" :row="row" :value="row.condition_check.cancel_price"/></span>
          <span v-if="row.condition_check.event_date"> · {{row.condition_check.event_date}} <FinanceValue field="price_cny" :row="row" :value="row.condition_check.event_close"/></span>
          <span v-if="row.condition_check.missing_date"> · 缺口 {{row.condition_check.missing_date}}</span>
          <div v-if="row.condition_check.results" class="result-grid">
            <div v-for="(o,h) in row.condition_check.results" :key="h" class="result-cell">
              <span>触发后 {{h}} 日</span><strong><FinanceValue field="return_pct" :value="o.return_pct"/></strong>
              <small>{{o.target_date||'目标日未确定'}} · {{detail(o)}}</small>
            </div>
          </div>
        </div>
        <div class="muted small">基准收盘价：<FinanceValue field="price_cny" :row="row" :value="row.base_close"/> <span v-if="row.base_price_version">· 价格 V{{row.base_price_version}}</span><span v-else-if="row.base_close">· 补充日线</span> · 入库 {{stamp(row.saved_at)}}（北京时间）</div>
        <div class="result-grid"><div v-for="h in horizons" :key="h" class="result-cell">
          <span>{{h}} 个交易日</span><strong><FinanceValue field="return_pct" :value="row.results[String(h)].return_pct"/></strong>
          <small>{{row.results[String(h)].target_date||'目标日未确定'}}</small><small>{{detail(row.results[String(h)])}}</small>
          <small v-if="row.results[String(h)].target_close!==null">收盘 <FinanceValue field="price_cny" :row="row" :value="row.results[String(h)].target_close"/> · {{row.results[String(h)].target_version?'V'+row.results[String(h)].target_version:'补充日线'}}</small>
        </div></div>
      </article>
    </div>
    <div v-else class="empty">该查询范围暂无首版观点记录。</div>
    <div class="pager"><n-button size="small" :disabled="page===0||busy||stale" @click="page--;load()">上一页</n-button><span>第 {{page+1}} 页 · 共 {{data.total}} 条</span><n-button size="small" :disabled="!data.has_more||busy||stale" @click="page++;load()">下一页</n-button></div>
  </n-card>
  <n-card v-else-if="busy" class="panel"><div class="empty">正在读取历史报告并计算…</div></n-card>
  <n-card v-else-if="fixedDate===''" class="panel"><div class="empty">暂无日报，请先归档报告。</div></n-card>
</template>
<style scoped>
.rule{margin:12px 0;padding:12px;border-left:3px solid #229980;background:var(--bg);border-radius:6px}
.verify-form{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;margin:12px 0}.verify-form label{display:flex;flex-direction:column;gap:5px;font-size:12px;min-width:110px}.verify-form input,.verify-form select{height:34px;max-width:100%;background:var(--panel);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px}.verify-form .n-input{max-width:150px}.verify-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:14px}.verify-kpis>div{background:var(--bg);border:1px solid var(--border);padding:12px;border-radius:8px}.verify-kpis span{display:block;font-size:12px;color:var(--muted)}.verify-kpis strong{display:block;font-size:22px;margin-top:5px}.observation-item{border:1px solid var(--border);border-radius:9px;padding:15px;margin-bottom:12px}.observation-item header{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;flex-wrap:wrap}.item-title,.item-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.item-title{font-weight:600}.reason{white-space:pre-wrap;overflow-wrap:anywhere;margin:9px 0;line-height:1.6}.observation-item>.small{margin-top:5px;white-space:pre-wrap;overflow-wrap:anywhere}.result-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:7px;margin-top:10px}.result-cell{border-radius:6px;background:var(--bg);padding:9px;min-width:0}.result-cell span,.result-cell small{display:block;color:var(--muted);font-size:11px;overflow-wrap:anywhere}.result-cell strong{display:block;font-size:19px;margin:4px 0;overflow-wrap:anywhere}@media(max-width:720px){.verify-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.result-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.result-cell strong{font-size:17px}.observation-item{padding:10px}}
</style>
