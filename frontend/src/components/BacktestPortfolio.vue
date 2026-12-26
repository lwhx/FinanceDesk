<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import {computed, ref, watch} from 'vue'
import {NAlert, NButton, NCard} from 'naive-ui'
import {api} from '../api'
import {errorMessage, strategyLabels, type PortfolioResult, type RunRecord} from '../backtest'
import BacktestChart from './BacktestChart.vue'

const props = defineProps<{runs: RunRecord[], dark: boolean}>()
const selected = ref<{run: RunRecord, weight: string}[]>([])
const capital = ref('100000')
const busy = ref(false)
const error = ref('')
const result = ref<PortfolioResult>()
const available = computed(() => props.runs.filter(run => !selected.value.some(a => a.run.id === run.id)))
const sum = computed(() => selected.value.reduce((n,a) => n + Math.round(Number(a.weight)*100), 0))
const valid = computed(() => selected.value.length >= 2 && sum.value === 10000 &&
  selected.value.every(a => Number(a.weight)>0 && /^\d+(\.\d{1,2})?$/.test(a.weight)) && Number(capital.value)>0)
function equalize() {
  const n = selected.value.length
  selected.value.forEach((a,i) => {
    a.weight = ((Math.floor(10000/n) + Number(i < 10000%n)) / 100).toFixed(2)
  })
}
function add(e:Event) {
  const el = e.target as HTMLSelectElement
  const run = available.value.find(r => r.id === el.value)
  el.value = ''
  if (!run || selected.value.length >= 8) return
  selected.value.push({run,weight:''})
  equalize()
}
watch([capital,selected], () => {result.value=undefined; error.value=''}, {deep:true})
async function analyze(){
  if(!valid.value || busy.value)return
  busy.value=true
  error.value=''
  result.value=undefined
  try{
    result.value=await api<PortfolioResult>('/backtests/portfolio',{
      initial_cash_cny:capital.value,
      allocations:selected.value.map(a=>({run_id:a.run.id,weight_pct:a.weight}))
    })
  }catch(e){error.value=errorMessage(e)}
  finally{busy.value=false}
}
</script>

<template>
  <n-card title="组合回测" class="panel">
    <p class="muted small">从下方历史回测的当前页添加 2 至 8 条相同区间的记录，翻页保留已选项。增删后自动均分，可修改权重。各账户独立重跑，按实际分配资金计算整手和费用，余分保留为现金。组合结果仅在本页展示。</p>
    <form @submit.prevent="analyze">
      <fieldset :disabled="busy">
        <label>组合本金（元）<input v-model.trim="capital" inputmode="decimal" required></label>
        <label>添加回测<select :disabled="selected.length>=8||!available.length" @change="add">
          <option value="">{{available.length?'选择历史记录':'本页暂无可添加记录'}}</option>
          <option v-for="r in available" :key="r.id" :value="r.id">{{r.market}}{{r.code}} · {{r.strategy}} · {{r.start_date}} 至 {{r.end_date}} · {{r.id.slice(0,8)}}</option>
        </select></label>
        <div v-for="a in selected" :key="a.run.id" class="part">
          <span>{{a.run.market}}{{a.run.code}} · {{a.run.strategy}} · {{a.run.id.slice(0,8)}}<br>
            <small>{{a.run.start_date}} 至 {{a.run.end_date}}</small></span>
          <label>权重 %<input inputmode="decimal" v-model.trim="a.weight" required></label>
          <n-button size="small" :disabled="busy" @click="selected=selected.filter(x=>x.run.id!==a.run.id);equalize()">移除</n-button>
        </div>
      </fieldset>
      <div class="actions">
        <span v-if="selected.length">{{selected.length}} 项 · {{Number.isFinite(sum)?(sum/100).toFixed(2)+'%':'检查权重'}} / 100%</span>
        <n-button v-if="selected.length" :disabled="busy" @click="equalize">平均分配</n-button>
        <n-button type="primary" attr-type="submit" :loading="busy" :disabled="!valid">分析组合</n-button>
      </div>
    </form>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="result">
      <h3>组合表现</h3>
      <dl>
        <div><dt>组合收益率</dt><dd><FinanceValue field="total_return_pct" :value="result.metrics.total_return_pct"/></dd></div>
        <div><dt>最大收盘回撤</dt><dd><FinanceValue field="max_drawdown_pct" :value="result.metrics.max_drawdown_pct"/></dd></div>
        <div><dt>期末权益</dt><dd><FinanceValue field="ending_equity_cny" :value="result.metrics.ending_equity_cny"/></dd></div>
        <div><dt>累计费用</dt><dd><FinanceValue field="total_fees_cny" :value="result.metrics.total_fees_cny"/></dd></div>
      </dl>
      <div class="table-scroll"><table>
        <thead><tr><th>策略</th><th>权重</th><th>本金</th><th>期末权益</th><th>收益率</th><th>收益贡献</th><th>费用</th><th>成交 / 受阻</th></tr></thead>
        <tbody><tr v-for="c in result.components" :key="c.run_id">
          <td>{{c.market}}{{c.code}} · {{strategyLabels[c.strategy]}} · {{c.run_id.slice(0,8)}}</td>
          <td><FinanceValue field="weight_pct" :value="c.weight_pct"/></td><td><FinanceValue field="initial_cash_cny" :value="c.initial_cash_cny"/></td><td><FinanceValue field="ending_equity_cny" :value="c.ending_equity_cny"/></td>
          <td><FinanceValue field="total_return_pct" :value="c.total_return_pct"/></td><td><FinanceValue field="contribution_pct" :value="c.contribution_pct"/></td><td><FinanceValue field="total_fees_cny" :value="c.total_fees_cny"/></td>
          <td><FinanceValue field="fill_count" :value="c.fill_count"/> / <FinanceValue field="blocked_count" :value="c.blocked_count"/></td>
        </tr></tbody>
      </table></div>
      <p class="muted small">分配余款 <FinanceValue field="residual_cash_cny" :value="result.metrics.residual_cash_cny"/>已计入组合权益，区间内不再平衡。</p>
      <div class="charts"><BacktestChart :data="result.equity" mode="equity" :dark="dark"/><BacktestChart :data="result.equity" mode="drawdown" :dark="dark"/></div>
    </template>
  </n-card>
</template>

<style scoped>
fieldset{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:12px;border:0;margin:0;padding:0}
label{display:grid;gap:5px;font-size:12px}
input,select{background:var(--panel);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:8px;width:100%}
label,fieldset,input,select,.part span{min-width:0;box-sizing:border-box;overflow-wrap:anywhere}
.part{grid-column:1/-1;display:grid;grid-template-columns:1fr 80px auto;align-items:center;gap:10px}
.actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:12px 0}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(140px,100%),1fr));gap:10px}
dt,small{font-size:12px;color:var(--muted)}
dd{font-size:18px;margin:0;font-weight:600;overflow-wrap:anywhere}

@media(max-width:600px){fieldset{grid-template-columns:minmax(0,1fr)}.part{font-size:12px}}
</style>
