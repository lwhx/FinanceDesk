<script setup lang="ts">
import { ref, watch, onMounted, computed } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api } from '../api'
import { beijingToday } from '../portfolio'
import { calendarDraft, explicitSessions, combineCalendar, monthCoverage } from '../marketRepair'
import {stamp} from '../time'
import {calendarAudit, credible, evidenceState, type CalendarRange as Range, type Evidence} from '../calendarAudit'
function traceable(s:Evidence){return evidenceState(s)==='recorded'}
type Trace={provider:string;tool:string;acquired_at:string}
type Previous=Trace & {trade_date:string}
type Revision={at:string;before:Previous[];after:Trace}
const correcting=ref(false),history=ref<Revision[]>(),auditError=ref(false)
let historyId=0
async function loadHistory(){
  const request=++historyId
  auditError.value=false
  history.value=undefined
  try{
    const result=await api<{entries:Revision[]}>('/market/calendar/corrections')
    if(request===historyId)history.value=result.entries
  }catch{if(request===historyId)auditError.value=true}
}
type Summary = {corrections?:Previous[];sources_added?:number;calendar_added:number;calendar_conflicts:string[];confirmation:string|null}
type Batch = {provider:string;tool:string;status:'verified';acquired_at:string;sessions:ReturnType<typeof explicitSessions>}
const emit = defineEmits<{changed:[]}>()
const rangeError=ref(false)
const listing=ref<Range>(), error=ref(''), notice=ref(''),busy=ref(false)
const source=ref(''), acquired=ref(''), text=ref(''), verified=ref(false)
const mcp=ref(''),imported=ref<ReturnType<typeof calendarDraft>>()
const provenance=ref(false)
const tool=ref('web-calendar')
const prompt=computed(()=>listing.value?'请查询 '+listing.value.start_date+' 至 '+listing.value.end_date+
  ' 的 A 股开休市日历。只依据可追溯的交易所公告或已核实的行情 MCP 结果，返回 sync_trading_calendar 预检参数 JSON。提供 provider、tool、带时区的 acquired_at、status="verified"、dry_run=true、sessions 数组。每行明确提供 trade_date 与布尔 is_open，未知日期跳过，不能将未返回的日期推断为休市。若来源只给交易日，仅列出明确开市的日期。不要执行写入。':'')
function importDraft(){
  if(!listing.value||busy.value)return
  error.value='';notice.value='';preview.value=undefined;verified.value=false
  try{
    const draft=calendarDraft(mcp.value,listing.value.start_date,listing.value.end_date)
    text.value=draft.text;source.value=draft.provider;acquired.value=draft.local;tool.value=draft.tool
    imported.value=draft;mcp.value=''
    notice.value='已填入来源与日期，请在下方逐日核对，确认来源后再预览。尚未写入日历。'
  }catch(e){error.value=e instanceof Error?e.message:'日历参数无效'}
}
const preview=ref<{batch:Batch;result:Summary}>()
watch(mcp,()=>{preview.value=undefined;verified.value=false},{flush:'sync'})
watch(provenance,()=>{correcting.value=false},{flush:'sync'})
watch([provenance,correcting],()=>{preview.value=undefined;verified.value=false;notice.value=""},{flush:"sync"})
watch([source,acquired,text,tool,verified],()=>{preview.value=undefined;notice.value='';error.value=''}, {flush:'sync'})
const currentYear=Number(beijingToday().slice(0,4))
const props=defineProps<{initialYear?:number}>()
const year=ref(props.initialYear??0)
const years=computed(()=>[...new Set([currentYear-1,currentYear,currentYear+1,props.initialYear??0])].filter(x=>x>0).sort())
const audit=computed(()=>listing.value?calendarAudit(listing.value):[])
const batchPanel=ref<HTMLDetailsElement>()
function prepare(evidence:boolean,correct=false){
  if(!batchPanel.value||busy.value||!listing.value)return
  provenance.value=evidence
  correcting.value=correct
  verified.value=false
  preview.value=undefined
  batchPanel.value.open=true
  batchPanel.value.scrollIntoView({block:'start'})
}
const outstanding=computed(()=>{
  if(!listing.value || !preview.value) return []
  if(provenance.value)return listing.value.missing
  const provided=new Set(preview.value.batch.sessions.map(s=>s.trade_date))
  return listing.value.missing.filter(day=>!provided.has(day))
})
watch([source,acquired,text,tool],()=>{verified.value=false;imported.value=undefined},{flush:'sync'})
const coverage=computed(()=>listing.value?monthCoverage(listing.value,provenance.value?[]:preview.value?.batch.sessions??[]):[])
const months=computed(()=>Array.from(new Set(listing.value?.missing.map(d=>d.slice(0,7)))))
function template(month='',sources?:Evidence[]){
  if(!listing.value)return
  const link=document.createElement('a')
  const rows=sources?sources.map(s=>s.trade_date+','+(s.is_open?'开市':'休市')):
    listing.value.missing.filter(d=>d.startsWith(month)).map(d=>d+',')
  link.href=URL.createObjectURL(new Blob([rows.join('\n')],{type:'text/csv'}))
  link.download=(sources?'calendar-source-':'calendar-')+(month||listing.value.start_date)+'.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
async function readFile(event:Event){
  const field=event.target as HTMLInputElement, files=Array.from(field.files??[])
  field.value=''
  if(!files.length || busy.value)return
  busy.value=true
  preview.value=undefined
  error.value=''
  verified.value=false
  text.value=''
  try{
    if(files.length>24||files.some(f=>f.size>48000))throw Error('文件过大，请分批处理。')
    tool.value="web-calendar"
    text.value=combineCalendar(await Promise.all(files.map(file=>file.text())))
    notice.value='合并 '+files.length+' 份清单，共 '+explicitSessions(text.value).length+' 天。请确认全部文件来自同一来源及采集批次。'
  }catch(e){error.value=e instanceof Error?e.message:'读取失败'}
  finally{busy.value=false}
}
let generation=0
async function refresh(){
  const request=++generation
  preview.value=undefined
  verified.value=false
  listing.value=undefined
  rangeError.value=false
  try {
    const years=year.value===-1?[currentYear,currentYear+1]:[year.value]
    const ranges=await Promise.all(years.map(y=>api<Range>('/market/calendar/gaps?evidence=true'+(y?'&year='+y:''))))
    const result={start_date:ranges[0].start_date,end_date:ranges[ranges.length-1].end_date,missing:ranges.flatMap(r=>r.missing),sources:ranges.flatMap(r=>r.sources??[])}
    if(request===generation)listing.value=result
  }catch {if(request===generation)rangeError.value=true}
}
async function submit(save:boolean) {
  if(busy.value || !verified.value) return
  busy.value=true; error.value='';notice.value=''
  try {
    const url=provenance.value?'/market/calendar/evidence'+(correcting.value?'?correct_invalid=true':''):'/market/calendar/sync'
    if(save){
      const p=preview.value
      if(!p?.result.confirmation)return
      const result=await api<Summary>(url,{...p.batch,dry_run:false,confirmation:p.result.confirmation})
      preview.value=undefined
      verified.value=false
      if(correcting.value)void loadHistory()
      notice.value=correcting.value?'已订正 '+result.corrections?.length+' 天异常来源，开休市记录未变。':provenance.value?'已补录 '+result.sources_added+' 天来源，开休市记录未变。':'已补入 '+result.calendar_added+' 天。已有日历保持不变。'
      emit('changed')
      await refresh()
      notice.value+=listing.value?' 刷新后仍缺 '+listing.value.missing.length+' 天。':' 尚未核实剩余缺口。'
    }else{
      if(!source.value.trim()||!acquired.value)throw new Error('请填写来源和采集时间。')
      if(!tool.value.trim())throw new Error('请填写来源工具。')
      if(!credible(source.value)||!credible(tool.value))throw Error('请填写可核实的来源及工具名称。')
      const batch:Batch={provider:source.value.trim(),tool:tool.value.trim(),status:'verified',
        acquired_at:imported.value?.acquired_at??(acquired.value+(acquired.value.length===16?':00':'')+'+08:00'),sessions:explicitSessions(text.value)}
      if(correcting.value&&batch.sessions.length>90)throw Error('订正异常来源每次最多 90 天。')
      if(imported.value&&(!listing.value||batch.sessions.some(s=>s.trade_date<listing.value!.start_date||s.trade_date>listing.value!.end_date)))
        throw Error('已切换查询范围，请重新导入日历。')
      if(year.value===-1 && (!listing.value || batch.sessions.some(s=>s.trade_date<listing.value!.start_date||s.trade_date>listing.value!.end_date)))
        throw Error('跨年批次只接受今年和明年，请核对日期范围。')
      if(year.value>0&&batch.sessions.some(s=>!s.trade_date.startsWith(year.value+'-')))
        throw Error('存在不属于所选年份的日期，请切换范围或分批提交。')
      preview.value={batch,result:await api<Summary>(url,{...batch,dry_run:true})}
    }
  }catch(e){
    preview.value=undefined
    const message=e instanceof Error?e.message:''
    error.value=message==='market_preview_changed'?'日历已变更，请重新预览。':
      /[\u4e00-\u9fff]/.test(message)?message:'请核对日期、格式和采集时间，不能使用未来的采集时间。'
  }finally{busy.value=false}
}
onMounted(refresh)
</script>
<template>
  <section>
    <div class="table-tools">
      <label>范围 <select v-model.number="year" :disabled="busy" @change="refresh">
        <option :value="0">未来 90 天</option><option :value="-1">今年及明年</option><option v-for="y in years" :key="y" :value="y">{{y}} 年全年</option>
      </select></label>
      <n-button size="small" :disabled="busy||!listing?.missing.length" @click="template()">下载待核对日期 CSV</n-button>
      <n-button size="small" :disabled="busy" @click="year=currentYear+1;refresh()">核对 {{currentYear+1}} 全年</n-button>
      <n-button size="small" :disabled="busy" @click="year=-1;refresh()">跨年度补全向导</n-button>
      <strong v-if="listing">{{year===-1?'跨年':year?year+' 年':'未来 90 天'}}日历缺口 {{listing.missing.length}} 天</strong>
      <span v-if="rangeError">无法读取日历缺口。</span>
      <span v-if="listing">{{listing.start_date}} 至 {{listing.end_date}}</span>
      <n-button size="small" :disabled="busy" @click="refresh">刷新日历缺口</n-button>
    </div>
    <n-alert v-if="listing?.missing.some(d=>d.slice(0,4)!==listing?.start_date.slice(0,4))" type="warning">
      跨年日历待补。请先按交易所公告逐日核对开市与休市，再展开下方批量补入，预览、确认并刷新缺口。未知日期不可直接当作休市。
    </n-alert>
    <section v-if="listing" aria-label="日历与来源分年核对">
      <strong>所选范围 · 日期与来源分年核对</strong>
      <div v-for="a in audit" :key="a.year">
        <p>{{a.year}} 年 · 覆盖 {{a.known}} / {{a.days}} 天 · 来源字段完整 {{a.recorded}} / {{a.known}} 天 · 无来源 {{a.noSource.length}} 天 · 来源异常 {{a.invalid.length}} 天</p>
        <div class="table-tools">
          <span v-if="a.missing.length">缺 {{a.missing.length}} 天，最早 {{a.missing[0]}}</span>
          <n-button v-if="a.missing.length" size="tiny" @click="template(a.year)">下载 {{a.year}} 缺口清单</n-button>
          <n-button v-if="a.noSource.length" size="tiny" @click="template(a.year,a.noSource)">下载 {{a.year}} 待补来源清单</n-button>
        </div>
        <details v-if="a.invalid.length"><summary>已有来源待复核 · 不自动覆盖</summary>
          <p>提供方、工具或采集时间无效。请对照原公告检查以下日期。</p>
          <p>{{a.invalid.map(s=>s.trade_date).join('、')}}</p>
          <n-button size="tiny" @click="template(a.year,a.invalid)">下载异常日期</n-button>
          <n-button size="tiny" :disabled="busy" @click="prepare(true,true)">订正异常来源</n-button>
        </details>
      </div>
      <details :open="year===-1">
        <summary>按年度分批核实、预览与补全</summary>
        <ol>
          <li>先下载各年度缺口清单，优先核对临近开市日期。按交易所公告填写开市或休市，不能确认的日期删除并保持未知。</li>
          <li>无来源日期另用待补来源清单，第二列是站内原记录。请独立核实，状态冲突时先排查，勿直接沿用。</li>
          <li>按同一来源、同一采集批次分别提交两类清单。填写提供方、工具和采集时间，逐日预览。保存后复查各年度缺口和来源完整性。</li>
        </ol>
        <div class="table-tools">
          <n-button size="small" :disabled="busy||!listing.missing.length" @click="prepare(false)">补全未知日期</n-button>
          <n-button size="small" :disabled="busy||!audit.some(a=>a.noSource.length)" @click="prepare(true)">仅为已核对日期补来源</n-button>
        </div>
        <p>切换模式保留已有输入，请核对清单与来源。来源字段完整仅表示有可追溯记录，仍须核实公告内容。</p>
      </details>
    </section>
    <details v-if="listing">
      <summary>逐月覆盖核验 · 已覆盖 {{coverage.reduce((n,m)=>n+m.known,0)}} 天 · {{preview?'预览后':'仍'}}缺 {{coverage.reduce((n,m)=>n+m.left,0)}} 天</summary>
      <div class="table-scroll"><table><thead><tr><th>月份</th><th>自然日</th><th>已覆盖</th><th>有来源记录</th><th>拟补</th><th>剩余缺口</th></tr></thead>
        <tbody><tr v-for="m in coverage" :key="m.month"><td>{{m.month}}</td><td>{{m.days}}</td><td>{{m.known}}</td><td>{{listing.sources.filter(s=>s.trade_date.startsWith(m.month)&&traceable(s)).length}}</td><td>{{m.added}}</td><td>{{m.left}}</td></tr></tbody>
      </table></div>
      <details><summary>核对日历来源 · {{listing.sources.filter(traceable).length}} / {{listing.sources.length}} 天有来源记录</summary>
        <p>请对照交易所公告核实开休市安排。无来源记录的日期须另行核实，未知日期保持空缺。</p>
        <div v-for="s in listing.sources" :key="s.trade_date">{{s.trade_date}} · {{s.is_open?'开市':'休市'}} · {{traceable(s)?s.provider+' / '+s.tool+' · '+stamp(s.acquired_at):'来源待核实'}}</div>
      </details>
      <p>仅统计明确记录的开休市日期。若有冲突请先核实，已覆盖不表示来源已复核。</p>
    </details>
    <details v-if="listing?.missing.length">
      <summary>分月补全向导 · {{months.length}} 个月待核对</summary>
      <p>按月下载缺失日期，对照交易所公告填写开市或休市，再导入并预览冲突。只补缺口，未确认的日期请从 CSV 中移除。</p>
      <div class="table-tools"><n-button v-for="month in months" :key="month" size="small" @click="template(month)">{{month}} · {{listing.missing.filter(d=>d.startsWith(month)).length}} 天</n-button></div>
    </details>
    <details v-if="listing?.missing.length"><summary>查看待核对日期</summary><p>{{listing.missing.join('、')}}</p></details>
    <details @toggle="($event.target as HTMLDetailsElement).open && loadHistory()">
      <summary>异常来源修订记录 · 最近 20 批</summary>
      <p v-if="auditError">修订记录读取失败，请重新展开。</p>
      <p v-else-if="history?.length===0">尚无订正记录</p>
      <details v-for="r in history" :key="r.at">
        <summary>{{stamp(r.at)}} · 订正 {{r.before.length}} 天 · {{r.after.provider}} / {{r.after.tool}}</summary>
        <p>新采集时间 {{stamp(r.after.acquired_at)}} · 开休市状态未变</p>
        <p v-for="old in r.before" :key="old.trade_date">{{old.trade_date}} 原来源 {{old.provider}} / {{old.tool}} · {{old.acquired_at}}</p>
      </details>
    </details>
    <details ref="batchPanel">
      <summary>批量补入开休市日期</summary>
      <p>每行填写日期及开市或休市，支持粘贴表格的两列。未列出的日期保持原状，每次最多 732 天。</p>
      <fieldset :disabled="busy">
        <details>
          <summary>MCP 日历补全向导 · 获取、核对、确认</summary>
          <p>先选范围，例如上方「核对 {{currentYear+1}} 全年」。复制请求给可读取日历的 MCP 客户端，再粘贴返回的预检参数。请勿粘贴令牌。</p>
          <textarea :value="prompt" readonly aria-label="MCP 日历查询请求" rows="4"/>
          <textarea v-model="mcp" maxlength="131072" aria-label="日历预检参数 JSON" rows="4"/>
          <p v-if="mcp.trim()">请先解析或清空 JSON，再预览下方清单。</p>
          <n-button size="small" :disabled="!listing||!mcp.trim()||busy" @click="importDraft">解析到下方清单</n-button>
        </details>
        <div class="table-tools">
          <label>来源工具 <input v-model="tool" maxlength="120"></label>
          <label>日历来源 <input v-model="source" maxlength="120" placeholder="例如交易所公告编号"></label>
          <label>采集时间（北京） <input v-model="acquired" type="datetime-local" step="1"></label>
        </div>
        <label>批量导入同来源两列 CSV（无表头，第二列填开市或休市）<input type="file" multiple accept=".csv,.txt" @change="readFile"></label>
        <textarea v-model="text" aria-label="开休市日期清单" rows="5" maxlength="24000" placeholder="2026-01-05 开市&#10;2026-01-10 休市"></textarea>
        <label><input type="checkbox" v-model="provenance" :disabled="busy"> 仅为已有日历补录来源</label>
        <label v-if="provenance"><input type="checkbox" v-model="correcting"> 仅订正已有的异常来源（最多 90 天）</label>
        <p v-if="correcting">逐行核对公告，保留修订前后记录。包含未知日期、开休市冲突、无来源或来源有效的日期时整批停止。</p>
        <p v-else-if="provenance">请独立核对公告并逐日填写。已留来源的日期跳过，缺少日期或状态不符会阻止整批提交。不新增日期，不覆盖原记录。</p>
        <label><input type="checkbox" v-model="verified"> 我已核实上述日期和开休市状态</label>
      </fieldset>
      <n-button size="small" :disabled="!!mcp.trim()||!verified||busy" @click="submit(false)">预览日历变更</n-button>
      <div v-if="preview">
        <template v-if="correcting">
          <p>拟订正 {{preview.result.corrections?.length}} 天，开休市状态不变。新来源 {{preview.batch.provider}} / {{preview.batch.tool}} · {{stamp(preview.batch.acquired_at)}}</p>
          <p v-for="old in preview.result.corrections" :key="old.trade_date">{{old.trade_date}} 原来源 {{old.provider}} / {{old.tool}} · {{old.acquired_at}}</p>
        </template>
        <p v-else>提交清单 · 开市 {{preview.batch.sessions.filter(s=>s.is_open).length}} 天 · 休市 {{preview.batch.sessions.filter(s=>!s.is_open).length}} 天 · 已有相同记录 {{preview.batch.sessions.length-preview.result.calendar_added-preview.result.calendar_conflicts.length}} 天</p>
        <p v-if="listing">当前范围仍有 {{outstanding.length}} 天未覆盖，空缺继续保持未知。</p>
        <details><summary>逐日核对本批全部开休市状态</summary>
          <div v-for="day in preview.batch.sessions" :key="day.trade_date">{{day.trade_date}} · {{day.is_open?'开市':'休市'}}</div>
        </details>
        <p v-if="provenance&&!correcting">拟补录来源 {{preview.result.sources_added}} 天 · 不修改开休市记录</p>
        <p v-else-if="!correcting">已核对 {{preview.batch.sessions.length}} 天，开市 {{preview.batch.sessions.filter(s=>s.is_open).length}} 天，拟新增 {{preview.result.calendar_added}} 天。</p>
        <n-alert v-if="preview.result.calendar_conflicts.length" type="warning">{{correcting?'以下日期不符合异常来源订正条件':provenance?'以下日期不存在或开休市冲突，请重新核对':'冲突日期保留本站记录'}} {{preview.result.calendar_conflicts.join('、')}}</n-alert>
        <n-button type="primary" size="small" :disabled="busy||!preview.result.confirmation||!(preview.result.calendar_added||preview.result.sources_added||preview.result.corrections?.length)" @click="submit(true)">{{correcting?'确认订正来源':provenance?'确认补录来源':'确认补入日历'}}</n-button>
      </div>
    </details>
    <n-alert v-if="notice" type="success">{{notice}}</n-alert>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
  </section>
</template>
<style scoped>
section{margin:14px 0;border-top:1px solid var(--border);padding-top:12px;overflow-wrap:anywhere}
summary{cursor:pointer}details{margin:10px 0}fieldset{border:none;min-width:0;padding:0 0 10px}
input,textarea{color:inherit;background:var(--bg);border:1px solid var(--border);padding:6px;border-radius:5px;max-width:100%;box-sizing:border-box}
textarea{display:block;width:100%;margin:10px 0}label{max-width:100%}
</style>
