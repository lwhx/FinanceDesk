<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import { ref, watch, computed } from 'vue'
import { NCard, NButton, NAlert, NTag } from 'naive-ui'
import { api } from '../api'
import { amount, errorText, beijingToday } from '../portfolio'

interface Holding { asset_type:string;industry:string; market:string; code:string; name:string; quantity:number; average_cost_cny:string|null }
interface Revision { version:number; as_of:string; source:string; report_version:number|null; actor:string; saved_at:string }
interface History { history:Revision[]; history_more:boolean }
interface Saved extends History {
  positions:Holding[]|null; sync:Revision|null
  quantity_comparison:'matched'|'different'|'unavailable'
}
interface Preview {
  confirmation:string; version:number; position_count:number; identical:boolean; report_version:number|null
  changes:{symbol:string;before:Holding|null;after:Holding|null;change:'changed'|'removed'|'added'}[]
}
const emit=defineEmits<{saved:[]}>()
const props=defineProps<{asOf:string;marketEpoch:number}>()
const url='/portfolio/sync'
const source=ref('ledger'), empty=ref(false), busy=ref(false), loading=ref(false)
const current=ref<Saved>(), preview=ref<Preview>(), error=ref(''), notice=ref('')
const draft=ref<Holding[]>([])
const sourceLabels:Record<string,string>={ledger:'本地账本',report:'正式盘后日报',provided:'自填持仓'}
const changes={added:'新增',removed:'移除',changed:'变更'}
const comparison={matched:'与账本数量一致',different:'与账本数量有差异',unavailable:'暂无可比账本或快照'}
const errors:Record<string,string>={
  ledger_unavailable:'所选日期尚未建立账本。可改用正式日报或自填持仓。',
  verified_snapshot_required:'所选日期没有已核实且含完整股数的正式盘后快照。',
  invalid_report_holding:'日报的名称或成本格式无法用于同步。',
  explicit_empty_confirmation_required:'来源显示空仓。如已核实，请勾选允许保存空仓后重新预览。',
  older_than_latest_sync:'已有日期更晚的快照，请调整上方统计日期。',
  preview_expired_or_changed:'预览已过期或数据有变，请刷新并重新核对差异。',
  validation_failed:'请核对市场、六位代码、正整数股数和成本（最多四位小数），同一股票只能填写一次。',
  too_many_positions:'一次最多同步 1,000 只股票。',
}
const body=computed(()=>({as_of:props.asOf,source:source.value,allow_empty:empty.value,
  ...(source.value==='provided'?{positions:draft.value.map(p=>({...p,average_cost_cny:p.average_cost_cny||null}))}:{})}))
let requestId=0
function reset(){ preview.value=undefined;notice.value='';error.value='' }
function add(){ draft.value.push({asset_type:'stock',industry:'',market:'SZ',code:'',name:'',quantity:100,average_cost_cny:null}) }
async function load(version?:number){
  const id=++requestId
  const previous=version?current.value:undefined
  reset();current.value=undefined
  if(!props.asOf || props.asOf>beijingToday()){loading.value=false;return}
  loading.value=true
  try{
    const response=await api<Saved>(url+'?as_of='+props.asOf+(version?'&version='+version:''))
    if(id!==requestId)return
    if(previous){
      // Keep the selected older revision in the dropdown until a full refresh.
      response.history=previous.history
      response.history_more=previous.history_more
    }
    current.value=response
  }catch(e){if(id===requestId)error.value=errorText(e)}
  finally{if(id===requestId)loading.value=false}
}
async function loadOlder(){
  const view=current.value
  const before=view?.history.at(-1)?.version
  if(!view||!before||loading.value||busy.value)return
  const id=++requestId
  loading.value=true;error.value=''
  try{
    const page=await api<History>(url+'/history?as_of='+props.asOf+'&before='+before)
    if(id!==requestId)return
    view.history.push(...page.history)
    view.history_more=page.history_more
  }catch(e){if(id===requestId)error.value=errorText(e)}
  finally{if(id===requestId)loading.value=false}
}
async function submit(save:boolean){
  const proof=preview.value?.confirmation
  const startedAtEpoch=props.marketEpoch
  if(busy.value || loading.value || (save && !proof))return
  const id=++requestId
  busy.value=true
  reset()
  try{
    const result=await api<Preview & {status:string}>(url,{...body.value,dry_run:!save,confirmation:save?proof:undefined})
    if(id!==requestId)return
    if(!save && startedAtEpoch!==props.marketEpoch){notice.value="行情或日历已更新，请重新预览。";return}
    if(!save){preview.value=result;return}
    empty.value=false
    emit('saved')
    await load()
    notice.value=result.status==='duplicate'?'持仓未变化，已沿用当前版本。':'已保存持仓快照 V'+result.version+'，原始账本和日报保持不变。'
  }catch(e){if(id===requestId)error.value=(e instanceof Error && errors[e.message])||errorText(e)}
  finally{busy.value=false}
}
function describe(p:Holding|null){
  return p ? [p.name,p.asset_type==='etf'?'ETF':'股票',p.industry,amount(p.quantity)+(p.asset_type==='etf'?' 份':' 股'),p.average_cost_cny===null?'成本未知':'成本 '+amount(p.average_cost_cny)+' 元'].filter(Boolean).join(' · ') : '—'
}
watch(()=>props.marketEpoch,()=>{
  if (preview.value) {
    reset()
    notice.value='行情或日历已更新。已保留草稿，请重新预览。'
  }
})
watch(body,reset,{deep:true})
watch(()=>props.asOf,()=>{empty.value=false;reset();void load()},{immediate:true})
watch(source,()=>{empty.value=false;if(source.value==='provided'&&!draft.value.length)add()})
</script>
<template>
  <n-card title="持仓同步" class="panel">
    <template #header-extra><n-button size="small" :disabled="busy" :loading="loading" @click="load()">刷新快照</n-button></template>
    <p class="muted">截至 {{asOf}} · MCP 默认优先读取已建立的账本，未建账时读取最近确认的快照。快照独立保存，不会生成交易或改写日报。</p>
    <template v-if="current?.sync">
      <div class="controls">
        <select aria-label="同步版本" :value="current.sync.version" :disabled="busy" @change="load(Number(($event.target as HTMLSelectElement).value))">
          <option v-for="r in current.history" :key="r.version" :value="r.version">V{{r.version}} · {{r.as_of}} · {{sourceLabels[r.source]}} · {{r.actor}}</option>
        </select>
        <n-button v-if="current.history_more" size="small" :disabled="busy||loading" @click="loadOlder">加载更早版本</n-button>
        <n-tag size="small" :type="current.quantity_comparison==='different'?'warning':'default'">{{comparison[current.quantity_comparison]}}</n-tag>
      </div>
      <div v-if="current.positions?.length" class="table-scroll"><table>
        <thead><tr><th>市场与代码</th><th>类型</th><th>行业或类别</th><th>名称</th><th>数量</th><th>平均成本</th></tr></thead>
        <tbody><tr v-for="p in current.positions" :key="p.market+p.code"><td>{{p.market}}{{p.code}}</td><td>{{p.asset_type==='etf'?'ETF':'股票'}}</td><td>{{p.industry||'—'}}</td><td>{{p.name||'—'}}</td><td><FinanceValue field="quantity" :value="p.quantity"/> {{p.asset_type==='etf'?'份':'股'}}</td><td><FinanceValue field="average_cost_cny" :value="p.average_cost_cny"/></td></tr></tbody>
      </table></div>
      <p v-else>此版本已确认为空仓。</p>
    </template>
    <p v-else-if="current" class="muted">当前日期尚无已确认的同步快照。</p>
    <div class="controls">
      <label>同步来源 <select v-model="source" :disabled="busy" aria-label="同步来源">
        <option value="ledger">本地账本</option><option value="report">当日最新正式盘后日报</option><option value="provided">自填完整持仓</option>
      </select></label>
      <label><input type="checkbox" v-model="empty" :disabled="busy"> 允许保存空仓</label>
    </div>
    <template v-if="source==='provided'">
      <p class="muted small">请填写全部持仓。新快照将移除没有列出的股票，成本未知时留空。</p>
      <div class="row" v-for="(p,i) in draft" :key="i">
        <select aria-label="市场" v-model="p.market" :disabled="busy"><option>SZ</option><option>SH</option><option>BJ</option></select>
        <select aria-label="证券类型" v-model="p.asset_type" :disabled="busy"><option value="stock">股票</option><option value="etf">ETF</option></select>
        <input v-model.trim="p.industry" maxlength="60" placeholder="行业或类别" :disabled="busy">
        <input v-model.trim="p.code" aria-label="代码" maxlength="6" inputmode="numeric" placeholder="六位代码" :disabled="busy">
        <input v-model.trim="p.name" aria-label="名称" maxlength="150" placeholder="名称（选填）" :disabled="busy">
        <label>股数 <input type="number" v-model.number="p.quantity" min="1" step="1" aria-label="股数" :disabled="busy"></label>
        <input v-model.trim="p.average_cost_cny" aria-label="平均成本" inputmode="decimal" placeholder="平均成本（元）" :disabled="busy">
        <n-button size="small" :disabled="busy" @click="draft.splice(i,1)">移除</n-button>
      </div>
      <n-button size="small" :disabled="busy||draft.length>=1000" @click="add">添加股票</n-button>
    </template>
    <div class="controls">
      <n-button size="small" :disabled="!current||busy" @click="submit(false)">预览同步差异</n-button>
      <span class="muted small">与最新已保存版本比较，预览有效期 10 分钟。</span>
    </div>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <n-alert v-if="notice" type="success">{{notice}}</n-alert>
    <template v-if="preview">
      <strong>{{asOf}} · {{sourceLabels[source]}}{{preview.report_version?' V'+preview.report_version:''}} · 共 {{preview.position_count}} 只 · {{preview.changes.length}} 项变化</strong>
      <n-alert v-if="!preview.position_count" type="warning">本次将保存完整空仓快照。</n-alert>
      <div v-if="preview.changes.length" class="table-scroll"><table>
        <thead><tr><th>股票</th><th>变动</th><th>原快照</th><th>新快照</th></tr></thead>
        <tbody><tr v-for="p in preview.changes" :key="p.symbol"><td>{{p.symbol}}</td><td>{{changes[p.change]}}</td><td>{{describe(p.before)}}</td><td>{{describe(p.after)}}</td></tr></tbody>
      </table></div>
      <p v-if="preview.identical">该日持仓与最新版本相同，无需重复保存。</p>
      <div class="controls">
        <n-button v-if="!preview.identical" type="primary" size="small" :loading="busy" @click="submit(true)">确认保存快照</n-button>
        <n-button size="small" @click="reset">取消预览</n-button>
      </div>
    </template>
  </n-card>
</template>
<style scoped>
.controls{display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin:12px 0}
.row{display:grid;grid-template-columns:68px 74px repeat(5,minmax(0,1fr)) auto;gap:8px;align-items:center;margin:10px 0}
.row label{display:flex;gap:6px;align-items:center;white-space:nowrap}
.row input,select{min-width:0;max-width:100%;color:var(--text);background:var(--panel);border:1px solid var(--border);padding:7px;border-radius:6px}
.row input{width:100%;box-sizing:border-box}
.table-scroll{max-height:360px}
.controls label{max-width:100%}
@media(max-width:1050px){.row{grid-template-columns:1fr 1fr}}
</style>
