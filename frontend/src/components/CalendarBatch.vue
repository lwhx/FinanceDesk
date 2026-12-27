<script setup lang="ts">
import { ref, watch, onMounted, computed } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api } from '../api'
import { beijingToday } from '../portfolio'
import { explicitSessions } from '../marketRepair'
type Range = {start_date:string; end_date:string; missing:string[]}
type Summary = {calendar_added:number;calendar_conflicts:string[];confirmation:string}
type Batch = {provider:string;tool:string;status:'verified';acquired_at:string;sessions:ReturnType<typeof explicitSessions>}
const emit = defineEmits<{changed:[]}>()
const rangeError=ref(false)
const listing=ref<Range>(), error=ref(''), notice=ref(''),busy=ref(false)
const source=ref(''), acquired=ref(''), text=ref(''), verified=ref(false)
const preview=ref<{batch:Batch;result:Summary}>()
watch([source,acquired,text,verified],()=>{preview.value=undefined;notice.value='';error.value=''}, {flush:'sync'})
const currentYear=Number(beijingToday().slice(0,4))
const year=ref(0)
const outstanding=computed(()=>{
  if(!listing.value || !preview.value) return []
  const provided=new Set(preview.value.batch.sessions.map(s=>s.trade_date))
  return listing.value.missing.filter(day=>!provided.has(day))
})
watch([source,acquired,text],()=>{verified.value=false},{flush:'sync'})
const months=computed(()=>Array.from(new Set(listing.value?.missing.map(d=>d.slice(0,7)))))
function template(month=''){
  if(!listing.value)return
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob([listing.value.missing.filter(d=>d.startsWith(month)).map(d=>d+',').join('\n')],{type:'text/csv'}))
  link.download='calendar-'+(month||listing.value.start_date)+'.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
async function readFile(event:Event){
  const field=event.target as HTMLInputElement, file=field.files?.[0]
  field.value=''
  if(!file || busy.value)return
  busy.value=true
  preview.value=undefined
  error.value=''
  verified.value=false
  text.value=''
  try{
    if(file.size>48000)throw Error('文件过大，请分批处理。')
    const raw=(await file.text()).trim()
    explicitSessions(raw)
    text.value=raw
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
    const ranges=await Promise.all(years.map(y=>api<Range>('/market/calendar/gaps'+(y?'?year='+y:''))))
    const result={start_date:ranges[0].start_date,end_date:ranges[ranges.length-1].end_date,missing:ranges.flatMap(r=>r.missing)}
    if(request===generation)listing.value=result
  }catch {if(request===generation)rangeError.value=true}
}
async function submit(save:boolean) {
  if(busy.value || !verified.value) return
  busy.value=true; error.value='';notice.value=''
  try {
    const url='/market/calendar/sync'
    if(save){
      const p=preview.value
      if(!p?.result.confirmation)return
      const result=await api<Summary>(url,{...p.batch,dry_run:false,confirmation:p.result.confirmation})
      preview.value=undefined
      verified.value=false
      notice.value='已补入 '+result.calendar_added+' 天。已有日历保持不变。'
      emit('changed')
      await refresh()
    }else{
      if(!source.value.trim()||!acquired.value)throw new Error('请填写来源和采集时间。')
      const batch:Batch={provider:source.value.trim(),tool:'web-calendar',status:'verified',
        acquired_at:acquired.value+':00+08:00',sessions:explicitSessions(text.value)}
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
        <option :value="0">未来 90 天</option><option :value="-1">今年及明年</option><option v-for="y in [...new Set([currentYear-1,currentYear,currentYear+1,2027])]" :key="y" :value="y">{{y}} 年全年</option>
      </select></label>
      <n-button size="small" :disabled="busy||!listing?.missing.length" @click="template()">下载待核对日期 CSV</n-button>
      <n-button size="small" :disabled="busy" @click="year=2027;refresh()">核对 2027 全年</n-button>
      <strong v-if="listing">{{year===-1?'跨年':year?year+' 年':'未来 90 天'}}日历缺口 {{listing.missing.length}} 天</strong>
      <span v-if="rangeError">无法读取日历缺口。</span>
      <span v-if="listing">{{listing.start_date}} 至 {{listing.end_date}}</span>
      <n-button size="small" :disabled="busy" @click="refresh">刷新日历缺口</n-button>
    </div>
    <n-alert v-if="listing?.missing.some(d=>d.slice(0,4)!==listing?.start_date.slice(0,4))" type="warning">
      跨年日历待补。请先按交易所公告逐日核对开市与休市，再展开下方批量补入，预览、确认并刷新缺口。未知日期不可直接当作休市。
    </n-alert>
    <details v-if="listing?.missing.length">
      <summary>分月补全向导 · {{months.length}} 个月待核对</summary>
      <p>按月下载缺失日期，对照交易所公告填写开市或休市，再导入并预览冲突。只补缺口，未确认的日期请从 CSV 中移除。</p>
      <div class="table-tools"><n-button v-for="month in months" :key="month" size="small" @click="template(month)">{{month}} · {{listing.missing.filter(d=>d.startsWith(month)).length}} 天</n-button></div>
    </details>
    <details v-if="listing?.missing.length"><summary>查看待核对日期</summary><p>{{listing.missing.join('、')}}</p></details>
    <details>
      <summary>批量补入开休市日期</summary>
      <p>每行填写日期及开市或休市，支持粘贴表格的两列。未列出的日期保持原状，每次最多 732 天。</p>
      <fieldset :disabled="busy">
        <div class="table-tools">
          <label>日历来源 <input v-model="source" maxlength="120" placeholder="例如交易所公告编号"></label>
          <label>采集时间（北京） <input v-model="acquired" type="datetime-local"></label>
        </div>
        <label>导入两列 CSV（无表头，第二列填开市或休市）<input type="file" accept=".csv,.txt" @change="readFile"></label>
        <textarea v-model="text" aria-label="开休市日期清单" rows="5" maxlength="24000" placeholder="2026-01-05 开市&#10;2026-01-10 休市"></textarea>
        <label><input type="checkbox" v-model="verified"> 我已核实上述日期和开休市状态</label>
      </fieldset>
      <n-button size="small" :disabled="!verified||busy" @click="submit(false)">预览日历变更</n-button>
      <div v-if="preview">
        <p>提交清单 · 开市 {{preview.batch.sessions.filter(s=>s.is_open).length}} 天 · 休市 {{preview.batch.sessions.filter(s=>!s.is_open).length}} 天 · 已有相同记录 {{preview.batch.sessions.length-preview.result.calendar_added-preview.result.calendar_conflicts.length}} 天</p>
        <p v-if="listing">当前范围仍有 {{outstanding.length}} 天未覆盖，空缺继续保持未知。</p>
        <details><summary>逐日核对本批全部开休市状态</summary>
          <div v-for="day in preview.batch.sessions" :key="day.trade_date">{{day.trade_date}} · {{day.is_open?'开市':'休市'}}</div>
        </details>
        <p>已核对 {{preview.batch.sessions.length}} 天，开市 {{preview.batch.sessions.filter(s=>s.is_open).length}} 天，拟新增 {{preview.result.calendar_added}} 天。</p>
        <n-alert v-if="preview.result.calendar_conflicts.length" type="warning">冲突日期保留本站记录 {{preview.result.calendar_conflicts.join('、')}}</n-alert>
        <n-button type="primary" size="small" :disabled="busy||!preview.result.calendar_added" @click="submit(true)">确认补入日历</n-button>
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
