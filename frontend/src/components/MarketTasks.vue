<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import TaskPrices from './TaskPrices.vue'
import { NAlert, NButton, NCard } from 'naive-ui'
import { api, apiPut } from '../api'
import { beijingToday } from '../portfolio'
import { stamp } from '../time'
import { draftKey, gapDraft, openDraft } from '../gapDraft'
import {
  classifyGaps, exemptions, gapBatches, holdingSymbols, repairTask, taskIssues, issueLabel, taskReasons, taskScope, taskStep,
  type SavedTask, type TaskProgress, type TaskScope,
} from '../marketRepair'

const props=defineProps<{positions?:unknown;reportDate?:string}>()
const holdings=computed(()=>holdingSymbols(props.positions))
const emit=defineEmits<{import:[];changed:[]}>()
const path='/market/tasks'
const today=beijingToday()
const start=ref(new Date(Date.parse(today)-89*86400000).toISOString().slice(0,10))
const end=ref(today), input=ref('')
const busy=ref(false), error=ref(''), notice=ref(''), copyNotice=ref('')
const archived=ref(false), page=ref(0), more=ref(false), tasks=ref<SavedTask[]>([])
const selected=ref(0), detail=shallowRef<TaskProgress>()
const symbol=ref(''), day=ref(''), reason=ref<keyof typeof taskReasons|''>('')
const issuePage=ref(0), limit=20
const rawExemptions=ref(''),applied=ref(''),classError=ref('')
const original=computed(()=>detail.value?taskIssues(detail.value):[])
const issues=computed(()=>classifyGaps(original.value,applied.value))
const exempted=computed(()=>issues.value.filter(i=>i.reasons.some(k=>k in exemptions)).length)
const draftInfo=ref(''),draftNote=ref(''),hasDraft=ref(false)
function draft(action:'check'|'load'|'save'|'delete'){
  if(!detail.value)return
  const key=draftKey(detail.value)
  draftNote.value=''
  try{
    const store=window.localStorage
    if(action==='delete'){
      store.removeItem(key)
      draftNote.value='已删除此范围的浏览器草稿，当前输入仍保留。'
    }
    if(action==='save'){
      store.setItem(key,gapDraft(key,original.value,rawExemptions.value))
      draftNote.value='已保存至此浏览器。'
    }
    const value=store.getItem(key)
    hasDraft.value=value!==null
    draftInfo.value=''
    if(value===null)return
    const saved=openDraft(key,original.value,value)
    draftInfo.value='本地草稿 · '+stamp(saved.at)+'（北京时间）'+
      (saved.stale.length?' · 已不符合免补条件的记录序号 '+saved.stale.join('、')+'，请移除或重新核对。':'')
    if(action==='load'){
      rawExemptions.value=saved.raw
      applied.value=''
      resetFilters()
      draftNote.value='已载入，尚未应用。请重新核实每条公告与当前缺口。'
    }
  }catch(e){
    draftNote.value=e instanceof Error&&!(e instanceof DOMException)&&!(e instanceof SyntaxError)
      ?e.message:'浏览器存储不可用或草稿损坏。仍可手工核对并导出。'
  }
}
watch(detail,()=>{
  rawExemptions.value=applied.value=classError.value=draftInfo.value=draftNote.value=''
  hasDraft.value=false
  if(detail.value)draft('check')
},{flush:'sync'})
watch(rawExemptions,()=>{
  applied.value=classError.value=draftNote.value=''
  if(reason.value in exemptions)resetFilters()
},{flush:'sync'})
function classify(){
  try{
    classifyGaps(original.value,rawExemptions.value)
    applied.value=rawExemptions.value;classError.value='';draftNote.value='已应用至当前清单，刷新后须再次核实。';resetFilters()
  }catch(e){classError.value=(e as Error).message}
}
const dates=computed(()=>[...new Set(issues.value.map(x=>x.day))])
const filtered=computed(()=>issues.value.filter(x=>
  (!symbol.value||!x.symbol||symbol.value===x.symbol)
  &&(!day.value||x.day===day.value)&&(!reason.value||x.reasons.includes(reason.value))))
const batches=computed(()=>gapBatches(filtered.value))
function exportBatches(){
  if(!detail.value||!filtered.value.length)return
  const {id,start_date,end_date}=detail.value
  const payload={id,start_date,end_date,...batches.value,items:filtered.value}
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}))
  link.download='market-gaps-'+(id||'preview')+'-'+start_date+'-'+end_date+'.json'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
const visible=computed(()=>filtered.value.slice(issuePage.value*limit,(issuePage.value+1)*limit))
const prompt=computed(()=>detail.value?repairTask(detail.value):'')
watch([symbol,day,reason],()=>{issuePage.value=0})
function resetFilters(){
  symbol.value='';day.value='';reason.value='';issuePage.value=0
}

async function run(action:()=>Promise<void>){
  if(busy.value)return
  busy.value=true;error.value='';notice.value='';copyNotice.value=''
  try{await action()}
  catch(e){
    const code=e instanceof Error?e.message:''
    error.value=code==='task_missing'?'任务已不存在，请刷新列表。'
      :['invalid_range','validation_failed'].includes(code)?'请核对日期和证券代码。'
      :'任务操作失败，请刷新后核对结果。重复提交同一范围不会新建任务。'
  }finally{busy.value=false}
}

async function readList(state:boolean,index:number){
  archived.value=state;page.value=index;more.value=false;tasks.value=[]
  const data=await api<{items:SavedTask[];more:boolean}>(path+'?archived='+state+'&offset='+index*10)
  tasks.value=data.items;more.value=data.more
}

function browse(state:boolean,index:number){
  return run(async()=>{
    detail.value=undefined;selected.value=0
    await readList(state,index)
  })
}

function pricesSaved(id:number){
  emit('changed')
  if(id===selected.value)void run(async()=>{
    await readProgress(id)
    notice.value='本批已核对并保存，任务进度已刷新。'
  })
}

async function readProgress(id:number,relist=false){
  selected.value=id;detail.value=undefined;resetFilters()
  const result=await api<TaskProgress>(path+'/'+id)
  detail.value=result
  if(relist||result.archived!==archived.value)await readList(result.archived,0)
}

watch([input,start,end],()=>{if(detail.value?.id===0){detail.value=undefined;notice.value=''}})
function create(temporary=false){
  let scope:TaskScope
  try{scope=taskScope(input.value,start.value,end.value,today)}
  catch(e){error.value=(e as Error).message;notice.value='';return}
  return run(async()=>{
    if(temporary){
      const key=JSON.stringify([input.value,start.value,end.value])
      const result=await api<Omit<TaskProgress,'id'|'archived'|'created_at'>>(path+'/preview',scope)
      if(key!==JSON.stringify([input.value,start.value,end.value]))return
      selected.value=0;resetFilters()
      detail.value={...result,id:0,archived:false,created_at:''}
      notice.value='临时清单已生成，未创建任务。'
      return
    }
    const saved=await api<{id:number;existing:boolean}>(path,scope)
    notice.value=saved.existing?'相同范围已保存，沿用任务 #'+saved.id+'。':'已创建任务 #'+saved.id+'。'
    await readProgress(saved.id,true)
  })
}

function archive(task:TaskProgress){
  return run(async()=>{
    const saved=await apiPut<{id:number;archived:boolean}>(path+'/'+task.id,{archived:!task.archived})
    notice.value='任务 #'+saved.id+(saved.archived?' 已归档，可随时恢复。':' 已恢复跟踪。')
    await readProgress(saved.id,true)
  })
}

async function copy(){
  const current=detail.value
  try{
    await navigator.clipboard.writeText(prompt.value)
    if(current===detail.value)copyNotice.value='已复制任务指引。'
  }catch{
    if(current===detail.value)copyNotice.value='无法访问剪贴板，请选中下方指引手动复制。'
  }
}
onMounted(()=>void browse(false,0))
</script>

<template>
  <n-card size="small" class="panel" title="历史行情补全任务">
    <p class="muted small">保存查询范围，刷新进度时按本地归档重算。每个任务可跟踪 1 至 20 只证券、最多 366 个自然日，不会自动下载或写入行情。</p>
    <details>
      <summary>从持仓补全历史日线</summary>
      <p>先核对开休市日历，再选取证券和日期。创建任务后核对缺口，使用任务中的补全指引取得未复权行情，预览导入后刷新任务进度。</p>
      <p v-if="!holdings.length">所选日报暂无可识别的持仓代码。可在每日复盘切换日期，或手动填写证券。</p>
      <template v-else>
        <p>{{reportDate}} 所选日报原始快照 · {{holdings.length}} 只。请核对是否仍持有。每次最多 20 只，只预填空白代码栏。</p>
        <n-button v-for="(_,i) in Math.ceil(holdings.length/20)" :key="i" size="small" :disabled="busy||!!input.trim()" @click="input=holdings.slice(i*20,i*20+20).join(' ')">
          填入第 {{i*20+1}}–{{Math.min(holdings.length,i*20+20)}} 只
        </n-button>
      </template>
    </details>
    <form class="row" @submit.prevent="create()">
      <label class="codes">证券代码
        <input v-model="input" placeholder="SH588710 SZ000823" :disabled="busy" maxlength="500" required>
      </label>
      <label>起始日 <input v-model="start" type="date" min="1990-01-01" :max="today" :disabled="busy" required></label>
      <label>截止日 <input v-model="end" type="date" min="1990-01-01" :max="today" :disabled="busy" required></label>
      <n-button size="small" attr-type="button" :disabled="busy" @click="create(true)">仅生成缺口清单</n-button>
      <n-button size="small" type="primary" attr-type="submit" :disabled="busy">创建补全任务</n-button>
    </form>
    <div class="row list">
      <select aria-label="任务状态" :value="String(archived)" :disabled="busy"
        @change="browse(($event.target as HTMLSelectElement).value==='true',0)">
        <option value="false">跟踪中</option><option value="true">已归档</option>
      </select>
      <select class="codes" aria-label="查看补全任务" :value="selected" :disabled="busy||!tasks.length"
        @change="run(()=>readProgress(Number(($event.target as HTMLSelectElement).value)))">
        <option value="0" disabled>{{tasks.length?'选择任务查看进度':busy?'正在读取任务':'本页暂无任务'}}</option>
        <option v-if="selected&&!tasks.some(t=>t.id===selected)" :value="selected" disabled>当前查看 #{{selected}} · 不在本页</option>
        <option v-for="t in tasks" :key="t.id" :value="t.id">#{{t.id}} · {{t.start_date}} 至 {{t.end_date}} · {{t.symbols.map(s=>s.market+s.code).join('、')}}</option>
      </select>
      <n-button size="tiny" :disabled="busy||!page" @click="browse(archived,page-1)">上一页</n-button>
      <span class="small">第 {{page+1}} 页</span>
      <n-button size="tiny" :disabled="busy||!more" @click="browse(archived,page+1)">下一页</n-button>
      <n-button size="tiny" :disabled="busy" @click="browse(archived,page)">刷新列表</n-button>
    </div>
    <p v-if="notice" role="status">{{notice}}</p>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <div v-if="selected" class="row">
      <strong>任务 #{{selected}}</strong>
      <template v-if="detail">
        <span>{{detail.start_date}} 至 {{detail.end_date}} · {{detail.archived?'已归档':'跟踪中'}}</span>
        <span class="small muted">{{stamp(detail.created_at)}} 创建（北京时间）</span>
      </template>
      <n-button size="small" :loading="busy" @click="run(()=>readProgress(selected))">刷新进度</n-button>
      <n-button v-if="detail" size="small" :disabled="busy" @click="archive(detail)">{{detail.archived?'恢复跟踪':'归档任务'}}</n-button>
    </div>
    <template v-if="detail">
      <p v-if="!detail.id">临时清单 · {{detail.start_date}} 至 {{detail.end_date}} · 可筛选与导出，保存行情前请创建任务。</p>
      <div class="row summary" aria-live="polite">
        <strong>{{exempted===detail.quotes_needed&&exempted&&!detail.calendar_missing.length?'缺价已分类，复核剩余冲突与依据':taskStep(detail)}}</strong>
        <span>未知日历 {{detail.calendar_missing.length}} 天</span>
        <span>开高低收齐全 {{detail.complete}} / {{detail.total}} 条</span>
        <span>待补 {{detail.quotes_needed-exempted}} 条 · 已核实无需报价 {{exempted}} 条</span>
        <span>量价冲突 {{detail.conflicts}} 条</span>
      </div>
      <details v-if="detail.quotes_needed||hasDraft">
        <summary>区分停牌、上市前和退市后缺口{{hasDraft?' · 有本地草稿':''}}</summary>
        <p>逐行填写证券、日期、原因、公告编号或公开链接，用英文逗号分隔。应用前请逐行核对原始公告。分类仅用于本次清单与导出，不改写行情和任务。</p>
        <p>点保存后，代码、日期与依据将保留在本浏览器，退出账号后仍保留。请勿在共用设备保存或填入私密信息。重新打开相同任务或临时清单时可载入，刷新后需重新核实再应用。</p>
        <p v-if="draftInfo">{{draftInfo}}</p>
        <p v-if="draftNote" role="status">{{draftNote}}</p>
        <textarea v-model="rawExemptions" maxlength="500000" aria-label="已核实免补日期" placeholder="SZ000823,YYYY-MM-DD,停牌,公告编号" rows="3"/>
        <div class="row">
          <n-button size="small" :disabled="busy||!rawExemptions.trim()" @click="classify">应用已核实分类</n-button>
          <n-button size="small" :disabled="busy||!rawExemptions.trim()" @click="draft('save')">{{hasDraft?'更新本地草稿':'保存本地草稿'}}</n-button>
          <n-button size="small" v-if="hasDraft" :disabled="busy||!!rawExemptions.trim()" @click="draft('load')">载入草稿至空白输入框</n-button>
          <n-button size="small" @click="rawExemptions=''">清除输入及本次分类</n-button>
          <n-button size="small" v-if="hasDraft" :disabled="busy" @click="draft('delete')">删除本地草稿</n-button>
        </div>
        <p v-if="classError" role="alert">{{classError}}</p>
      </details>
      <details v-if="filtered.length">
        <summary>按证券和日期生成补全清单 · 当前筛选全部 {{filtered.length}} 项</summary>
        <p>日历待核 {{batches.calendar.length}} 天 · 冲突或已分类免补 {{batches.review.length}} 条，单独复核，不加入报价请求。导出仅供查询核对，不自动写入。</p>
        <n-button size="small" @click="exportBatches">导出分组缺口 JSON</n-button>
        <details v-for="r in batches.requests" :key="r.symbol"><summary>{{r.symbol}} · 待查询 {{r.dates.length}} 天</summary>{{r.dates.join('、')}}</details>
      </details>
      <TaskPrices v-if="detail.id&&!detail.archived" :key="detail.id" :task="detail" @saved="pricesSaved"/>
      <p class="muted small">每只证券每个已收盘交易日计一条。成交量冲突可能与价格缺口重叠，开高低收齐全时仍需复核冲突。<strong v-if="detail.waiting">今日尚未收盘，收盘后请刷新。</strong></p>
      <div class="row symbols" aria-label="按证券筛选开高低收缺口和冲突">
        <button :aria-pressed="!symbol" @click="symbol=''">全部证券</button>
        <button v-for="s in detail.symbols" :key="s.market+s.code" :aria-pressed="symbol===s.market+s.code"
          @click="symbol=s.market+s.code">{{s.market}}{{s.code}} · {{s.complete}} / {{s.sessions}}</button>
      </div>
      <template v-if="issues.length">
        <div class="row">
          <select v-model="day" aria-label="缺口或冲突日期">
            <option value="">全部日期</option><option v-for="d in dates" :key="d">{{d}}</option>
          </select>
          <select v-model="reason" aria-label="缺口或冲突类别">
            <option value="">全部类别</option><option v-for="(name,key) in taskReasons" :key="key" :value="key">{{name}}</option>
          </select>
          <span class="small">共 {{filtered.length}} 行 · 未知日历对全部证券生效</span>
          <n-button size="tiny" @click="resetFilters">重置筛选</n-button>
        </div>
        <div v-if="visible.length" class="table-scroll issues">
          <table>
            <thead><tr><th>日期</th><th>证券</th><th>待核对</th></tr></thead>
            <tbody><tr v-for="item in visible" :key="item.day+item.symbol">
              <td><button class="text-link" @click="day=item.day">{{item.day}}</button></td>
              <td><button v-if="item.symbol" class="text-link" @click="symbol=item.symbol">{{item.symbol}}</button><span v-else>全部证券</span></td>
              <td>{{issueLabel(item)}} {{item.evidence}}</td>
            </tr></tbody>
          </table>
        </div>
        <p v-else class="muted">当前筛选下没有待核对项。</p>
        <div v-if="filtered.length>limit" class="row">
          <n-button size="tiny" :disabled="!issuePage" @click="issuePage--">上一组</n-button>
          <span>第 {{issuePage+1}} / {{Math.ceil(filtered.length/limit)}} 组</span>
          <n-button size="tiny" :disabled="(issuePage+1)*limit>=filtered.length" @click="issuePage++">下一组</n-button>
        </div>
        <p class="muted small">先核对日历、上市和停牌状态。价格冲突请对照归档与补充行情，成交量冲突请核对股、份、手的换算。保留无法核实的缺口，不补零或覆盖原值。</p>
        <details>
          <summary>复制 MCP 补全任务指引</summary>
          <p>指引包含整个任务的日期和证券代码，不受上方筛选影响。请发给已连接 FinanceDesk 和行情数据源的客户端。查询需要 market.read 和 research.read，补录还需 market.sync，保存前逐批确认。</p>
          <textarea aria-label="多证券 MCP 补全任务" readonly rows="5" :value="prompt" @focus="($event.target as HTMLTextAreaElement).select()"></textarea>
          <div class="row">
            <n-button size="small" @click="copy">复制指引</n-button><span role="status">{{copyNotice}}</span>
          </div>
        </details>
        <n-button size="small" @click="emit('import')">预览补全文件</n-button>
      </template>
    </template>
  </n-card>
</template>

<style scoped>
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0;min-width:0}
.codes{flex:1 1 210px;min-width:0}
label{display:flex;align-items:center;gap:6px;max-width:100%;white-space:nowrap}
.codes input{flex:1;min-width:0}
input,select,textarea,.symbols button{min-width:0;max-width:100%;padding:5px 7px;border:1px solid var(--border);border-radius:6px;color:inherit;background:var(--bg);font:inherit}
.list{border-top:1px solid var(--border);padding-top:10px}
.summary{background:var(--bg);padding:10px;border-radius:6px;gap:6px 18px}
.summary strong{color:var(--accent)}
.symbols button{font-size:13px;line-height:1.45}
.symbols button[aria-pressed=true]{border-color:var(--accent);color:var(--accent);font-weight:600}
.issues{max-height:270px}
th,td{padding:7px 8px}
th{position:sticky;top:0;background:var(--bg)}
td:first-child,td:nth-child(2){width:115px;white-space:nowrap}
summary{cursor:pointer;color:var(--accent)}
details,p{overflow-wrap:anywhere;margin:8px 0}
textarea{width:100%;resize:vertical;font-size:13px}
@media(max-width:620px){
  .codes{flex-basis:100%}
  label{flex-wrap:wrap;gap:3px}
  .row{gap:7px}
  th,td{padding:6px 4px;min-width:58px}
  td:first-child,td:nth-child(2){width:auto}
  .symbols button{min-height:34px}
}
</style>
