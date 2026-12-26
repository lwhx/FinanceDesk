<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { NCard,NButton,NAlert,NTag,NInput } from 'naive-ui'
import { api } from '../api'
import { sideLabels, errorText, beijingToday, tradeDefaults, type Trade, type TradePage } from '../portfolio'

const emit=defineEmits<{stock:[market:string,code:string,name:string,assetType?:string]}>()
const props=defineProps<{openingDate?:string}>()
const today=beijingToday(),initial=tradeDefaults(today,props.openingDate)
const day=ref(initial.day),clock=ref<string>(initial.clock),market=ref('SZ'),code=ref(''),name=ref('')
const assetType=ref('stock'),industry=ref('')
const side=ref<Trade['side']>(initial.side),quantity=ref(''),price=ref(''),fee=ref('0'),note=ref('')
const rows=ref<Trade[]>([]),page=ref(0),more=ref(false),showVoid=ref(true),queryMarket=ref('SZ'),queryCode=ref('')
const saving=ref(false),loading=ref(false),error=ref(''),notice=ref(''),voidId=ref<number|null>(null),voidReason=ref('')
const limit=30
let sequence=0, pendingId='',pendingSignature=''
watch(side,(v)=>{if(v==='opening'){clock.value='00:00:00';fee.value='0'}else if(clock.value==='00:00:00')clock.value='09:30:00'})
const valid=computed(()=>!!day.value&&day.value<=today&&/^[0-9]{6}$/.test(code.value)&&
  /^[1-9][0-9]*$/.test(quantity.value)&&Number(quantity.value)<=100000000&&
  /^-?[0-9]+(\.[0-9]{1,4})?$/.test(price.value)&&Math.abs(Number(price.value))<=1000000&&
  (side.value==='opening'||Number(price.value)>0)&&
  /^[0-9]+(\.[0-9]{1,2})?$/.test(fee.value)&&Number(fee.value)<=1000000000&&
  /^\d{2}:\d{2}(:\d{2})?$/.test(clock.value))
async function load(reset=false){
  if(reset)page.value=0
  const seq=++sequence;loading.value=true;error.value=''
  const params=new URLSearchParams({limit:String(limit),offset:String(page.value*limit),include_voided:String(showVoid.value)})
  if(queryCode.value.trim()){
    if(!/^[0-9]{6}$/.test(queryCode.value.trim())){error.value='请输入六位股票代码';loading.value=false;return}
    params.set('market',queryMarket.value);params.set('code',queryCode.value.trim())
  }
  try{const data=await api<TradePage>('/trades?'+params);if(seq===sequence){rows.value=data.items;more.value=data.has_more}}
  catch(e){if(seq===sequence)error.value=errorText(e)}
  finally{if(seq===sequence)loading.value=false}
}
function reset(){
  code.value='';name.value='';industry.value='';quantity.value='';price.value='';fee.value='0';note.value=''
  pendingId='';pendingSignature=''
}
async function save(){
  if(!valid.value||saving.value)return
  saving.value=true;error.value='';notice.value=''
  try{
    const payload={trade_date:day.value,trade_time:clock.value.length===5?clock.value+':00':clock.value,
      market:market.value,code:code.value,name:name.value,asset_type:assetType.value,industry:industry.value,side:side.value,quantity:Number(quantity.value),
      unit_price_cny:price.value,fee_cny:side.value==='opening'?'0':fee.value,note:note.value}
    const signature=JSON.stringify(payload)
    if(!pendingId||signature!==pendingSignature){pendingId=crypto.randomUUID();pendingSignature=signature}
    const data=await api<{status:string;trade:Trade}>('/trades',{...payload,client_id:pendingId})
    notice.value=data.status==='duplicate'?'该笔交易已存在，未重复录入。':'交易记录已保存。'
    reset();queryCode.value='';await load(true)
  }catch(e){error.value=errorText(e)}
  finally{saving.value=false}
}
async function confirmVoid(){
  if(voidId.value===null||!voidReason.value.trim()||saving.value)return
  saving.value=true;error.value='';notice.value=''
  try{await api('/trades/'+voidId.value+'/void',{reason:voidReason.value.trim()});notice.value='交易已作废，保留原始记录及原因。';voidId.value=null;voidReason.value='';await load(true)}
  catch(e){error.value=errorText(e)}
  finally{saving.value=false}
}
function chooseVoid(t:Trade){voidId.value=t.id;voidReason.value='';notice.value='';error.value=''}
onMounted(()=>void load())
</script>
<template>
  <n-alert type="info" :show-icon="false">本地交易账本与 Dot 日报快照相互独立。首次录入时可使用期初持仓建立成本；历史报告不会被改写，也不会自动向 Dot 同步。</n-alert>
  <n-alert v-if="error" type="error" closable @close="error=''">{{error}}</n-alert>
  <n-alert v-if="notice" type="success" closable @close="notice=''">{{notice}}</n-alert>
  <n-card title="新增交易记录" class="panel">
    <form class="journal-form" @submit.prevent="save">
      <label>类型<select v-model="side"><option value="buy">买入</option><option value="sell">卖出</option><option value="opening">期初持仓</option></select></label>
      <label>成交日期（北京时间）<input type="date" v-model="day" :max="today" required></label>
      <label>成交时间<input type="time" v-model="clock" step="1" :disabled="side==='opening'" required></label>
      <label>市场<select v-model="market"><option value="SH">沪市 SH</option><option value="SZ">深市 SZ</option><option value="BJ">北交所 BJ</option></select></label>
      <label>证券类型<select v-model="assetType"><option value="stock">股票</option><option value="etf">ETF</option></select></label>
      <label>行业或类别（选填）<input v-model.trim="industry" maxlength="60" placeholder="如电子、宽基"></label>
      <label>证券代码<input v-model.trim="code" inputmode="numeric" maxlength="6" placeholder="六位代码" required></label>
      <label>证券名称（可选）<input v-model.trim="name" maxlength="150"></label>
      <label>数量（股或份）<input v-model="quantity" inputmode="numeric" placeholder="例如 100" required></label>
      <label>{{side==='opening'?'期初成本（元/单位）':'成交价（元/单位）'}}<input v-model="price" inputmode="decimal" placeholder="最多四位小数" required></label>
      <label>全部交易费用（元）<input v-model="fee" inputmode="decimal" :disabled="side==='opening'" required></label>
      <label class="wide">交易理由 / 备注（可选）<textarea v-model="note" maxlength="2000" rows="3" placeholder="记录交易依据，方便后续复盘"></textarea></label>
      <p v-if="side==='opening'" class="muted small wide">请核实日期及当日零时的持仓数量，收盘快照可能已包含当天成交。每只证券仅允许第一条有效记录为期初持仓。期初成本包含历史费用，允许负值。请勿重复录入已计入期初的成交。</p>
      <div class="wide"><n-button type="primary" attr-type="submit" :disabled="!valid" :loading="saving">保存交易</n-button></div>
    </form>
  </n-card>
  <n-card title="交易记录" class="panel">
    <div class="table-tools"><div class="journal-tools"><select v-model="queryMarket" aria-label="市场"><option>SH</option><option>SZ</option><option>BJ</option></select><n-input v-model:value="queryCode" size="small" placeholder="六位股票代码，可留空" maxlength="6" clearable/><n-button size="small" @click="load(true)" :loading="loading">查询</n-button><label><input type="checkbox" v-model="showVoid" @change="load(true)">显示作废</label></div></div>
    <div v-if="voidId!==null" class="void-box"><strong>作废交易 #{{voidId}}</strong><p class="muted small">不会删除原始记录，但会重新计算本地账本；若后续持仓不足，将拒绝作废。</p><n-input v-model:value="voidReason" maxlength="500" placeholder="请输入作废原因"/><div class="journal-tools"><n-button size="small" type="error" :loading="saving" :disabled="!voidReason.trim()" @click="confirmVoid">确认作废</n-button><n-button size="small" @click="voidId=null">取消</n-button></div></div>
    <div v-if="rows.length" class="table-scroll"><table><thead><tr><th>时间</th><th>证券</th><th>方向</th><th>数量</th><th>价格</th><th>费用</th><th>备注</th><th>状态 / 操作</th></tr></thead><tbody><tr v-for="t in rows" :key="t.id">
      <td>{{t.trade_date}} {{t.trade_time}}</td><td><button class="text-link" @click="emit('stock',t.market,t.code,t.name,t.asset_type)">{{t.name||t.code}}<br>{{t.market}}{{t.code}} · {{t.asset_type==='etf'?'ETF':'股票'}}</button></td><td>{{sideLabels[t.side]}}</td><td><FinanceValue field="quantity" :value="t.quantity"/> {{t.asset_type==='etf'?'份':'股'}}</td><td><FinanceValue field="unit_price_cny" :row="t" :value="t.unit_price_cny"/></td><td><FinanceValue field="fee_cny" :value="t.fee_cny"/></td><td>{{t.note||'—'}}</td><td><template v-if="t.voided_at"><n-tag size="small">已作废</n-tag><p class="muted small">{{t.void_reason}}</p></template><n-button v-else size="tiny" secondary @click="chooseVoid(t)" :disabled="saving">作废</n-button></td>
    </tr></tbody></table></div>
    <div v-else class="empty">{{loading?'正在加载':'暂无交易记录'}}</div>
    <div class="pager"><n-button size="small" :disabled="page===0||loading" @click="page--;load()">上一页</n-button><span>第 {{page+1}} 页</span><n-button size="small" :disabled="!more||loading" @click="page++;load()">下一页</n-button></div>
  </n-card>
</template>
<style scoped>
.journal-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.journal-form label{display:flex;flex-direction:column;gap:6px;font-size:13px}.journal-form input,.journal-form textarea,.journal-form select,.journal-tools select{width:100%;border:1px solid var(--border);border-radius:6px;background:var(--panel);color:var(--text);padding:9px;min-width:0}.journal-form .wide{grid-column:1/-1}.journal-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.journal-tools select{width:75px}.journal-tools .n-input{width:220px}.void-box{padding:12px;border:1px solid var(--border);border-radius:8px;margin-bottom:12px}.void-box .journal-tools{margin-top:8px}@media(max-width:650px){.journal-form{grid-template-columns:repeat(2,minmax(0,1fr))}.journal-tools .n-input{width:160px}}
</style>
