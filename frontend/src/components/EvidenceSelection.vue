<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {api,type ReportEnvelope} from '../api'
import type {ReportKey} from '../recheck'
import {fieldLabel} from '../sections'
import ArchiveValue from './ArchiveValue.vue'
import {groupFields} from '../archiveFields'
import GroupedValue from './GroupedValue.vue'
import {candidates,candidateGroups,groupedRows,purpose,purposeLabel,selectionIssue} from '../repairTools'
import {stamp} from '../time'
const props=defineProps<{revision:ReportKey;busy:boolean}>()
const emit=defineEmits<{draft:[raw:string];reset:[];working:[boolean]}>()
type Source={symbols?:string[];security_type?:string;price_basis?:string;id:string;data_date:string;provider:string;tool:string;status:string;acquired_at:string}
type Row=Record<string,unknown>
const report=ref<ReportEnvelope>(),loading=ref(false),error=ref('')
const sections=['market_indices','sector_rankings','stock_daily','dragon_tiger_list','portfolio_snapshot']
const section=ref('market_indices'),ids=ref<string[]>([]),numbers=ref<number[]>([]),reviewed=ref(false)
const overrides=ref<Record<number,string[]>>({})
function chosen(n:number){return overrides.value[n]??ids.value}
function issue(n:number){
  const row=records.value[n-1]
  return row?selectionIssue(section.value,row,chosen(n),choices.value[n-1]):'记录不存在'
}
const invalid=computed(()=>numbers.value.filter(n=>issue(n)))
const complete=computed(()=>invalid.value.length===0)
const reviewRows=computed(()=>numbers.value.slice(0,500).map(n=>{
  const row=records.value[n-1]
  const after:Row={trade_date:props.revision.trade_date,source_ids:chosen(n),verification_status:'verified'}
  const fields=Object.keys(after).filter(k=>k==='source_ids'?
    !Array.isArray(row[k])||row[k].length!==chosen(n).length||row[k].some((x,i)=>chosen(n)[i]!==x):row[k]!==after[k])
  return {n,row,after,fields,problem:issue(n)}
}))
function toggle(n:number,id:string){
  const old=overrides.value[n]??[]
  overrides.value[n]=old.includes(id)?old.filter(i=>i!==id):[...old,id]
}
watch(numbers,()=>{for(const n of Object.keys(overrides.value))if(!numbers.value.includes(+n))delete overrides.value[+n]})
const changes=ref<{row:number;fields:string[];source_ids?:string[]}[]>([]),page=ref(0)
const records=computed(()=>(report.value?.report[section.value]??[]) as Row[])
const meta=computed(()=>report.value?.report.data_quality[section.value])
const sources=computed(()=>(report.value?.report.data_sources as Source[]||[]).filter(s=>
  meta.value?.source_ids?.includes(s.id)&&s.data_date===props.revision.trade_date&&s.status==='verified'))
function suggest(row:Row){
  const r=report.value?.report
  return r?candidates(section.value,row,sources.value,props.revision.trade_date,r.generated_at,props.revision.report_type==='post_market'):[]
}
const choices=computed(()=>records.value.map(suggest))
const allowedDefaults=computed(()=>new Set(choices.value.flatMap(list=>list.map(s=>s.id))))
const groups=computed(()=>{
  const suggestions=new Map(records.value.map((row,i)=>[row,choices.value[i]]))
  return candidateGroups(records.value,row=>suggestions.get(row)??[]).map(g=>({
    id:g.id,lines:g.lines.filter(n=>!selectionIssue(section.value,records.value[n-1],[g.id],choices.value[n-1]))
  })).filter(g=>g.lines.length)
})
const batch=computed(()=>groupedRows(groups.value))
function chooseBatch(start:number){
  const chunk=batch.value.slice(start,start+500)
  overrides.value=Object.fromEntries(chunk.map(({n,id})=>[n,[id]]))
  numbers.value=chunk.map(x=>x.n)
  ids.value=[];page.value=Math.floor((numbers.value[0]-1)/10);reviewed.value=false
}

function choose(id:string,lines:number[]){
  overrides.value={};ids.value=[id];numbers.value=lines.slice(0,500);page.value=Math.floor((lines[0]-1)/10);reviewed.value=false
}
const labels:Record<string,string>={
  evidence_incompatible:'来源与代码、证券类型或口径不匹配。',evidence_basis_required:'请用完整修订稿核对未复权口径。',
  evidence_review_required:'请核实来源及行号。',evidence_conflict:'已有来源或日期冲突，请改用完整修订稿。',
  evidence_source_invalid:'来源日期、采集时间或核实状态不符。收盘来源须在当日 15:00 后取得。',
  evidence_module_invalid:'模块尚未核实或来源重复，请先用完整修订稿核对。',repair_duplicate:'所选证据与原记录一致。',
  base_version_mismatch:'已有新版，请重新复检。'
}
watch(section,()=>{ids.value=[];numbers.value=[];overrides.value={};page.value=0})
watch([section,ids,numbers,overrides],()=>{reviewed.value=false},{deep:true})
watch([section,ids,numbers,reviewed,overrides],()=>{emit('reset');changes.value=[];error.value=''},{deep:true})
async function load(){
  const r=props.revision
  loading.value=true
  try{
    const data=await api<ReportEnvelope>('/reports/'+r.trade_date+'?report_type='+r.report_type+'&version='+r.version)
    if(data.version!==r.version||data.is_test||data.latest_version!==r.version)throw Error()
    report.value=data
    section.value=sections.find(s=>(data.report[s] as Row[])?.length)??sections[0]
  }catch{error.value='无法取得最新正式稿，请重新复检。'}
  finally{loading.value=false;emit('working',false)}
}
async function build(){
  if(!complete.value||!reviewed.value||!numbers.value.length||numbers.value.length>500)return
  emit('working',true);loading.value=true;error.value='';emit('reset')
  const {trade_date,report_type,version}=props.revision
  try{
    const draft=await api<{raw:string;changes:typeof changes.value}>('/report-repairs/evidence',{
      trade_date,report_type,version,section:section.value,rows:numbers.value,source_ids:ids.value,row_sources:overrides.value,reviewed:reviewed.value})
    changes.value=draft.changes
    emit('draft',draft.raw)
  }catch(e){error.value=(e instanceof Error&&labels[e.message])||'无法生成修订稿，请核对后重试。'}
  finally{loading.value=false;emit('working',false)}
}
</script>
<template>
  <details>
    <summary>按原始来源补全行证据</summary>
    <p>仅对照同日已核实来源补充日期、来源编号和行核实状态。新闻、公告、财报、日历及净值等来源不能用于行情核实。不会填入价格、覆盖冲突来源或提升整个模块的状态。</p>
    <fieldset :disabled="busy||loading">
      <button v-if="!report" type="button" @click="load">读取此版来源与原始记录</button>
      <template v-else>
        <label>待核模块 <select v-model="section"><option v-for="s in sections" :key="s" :value="s">{{fieldLabel(s)}}</option></select></label>
        <p v-if="!sources.length||!['partial','verified'].includes(meta?.status||'')">无可用模块来源，请用完整修订稿补充原始证据。</p>
        <template v-else>
          <label v-for="s in sources" :key="s.id" class="line"><input type="checkbox" v-model="ids" :value="s.id" :disabled="!allowedDefaults.has(s.id)"> {{s.id}} · {{purposeLabel[purpose(s)]}}{{allowedDefaults.has(s.id)?'':'（无匹配行）'}} · {{s.provider}} / {{s.tool}} · {{stamp(s.acquired_at)}} 北京时间</label>
          <p class="muted small">展开一行查看候选来源，按原行引用、工具类型与采集时间提示。候选不证明数值属实。默认来源仅对匹配行有效。未声明代码范围须人工核对，不得推定适用。</p>
          <details>
            <summary>按唯一候选来源批量选行 · {{groups.length}} 组</summary>
            <p>仅匹配原始单一引用或唯一同类工具。跳过多义、日期冲突及证据齐全的行。选择会替换当前勾选，仍需人工逐行确认。</p>
            <button v-for="n in groups.length>1?Math.ceil(batch.length/500):0" :key="n" type="button" @click="chooseBatch((n-1)*500)">
              合并选择各组 · 第 {{n}} 批（{{Math.min(500,batch.length-(n-1)*500)}} 行，逐行绑定）
            </button>
            <div v-for="g in groups" :key="g.id">
              <button v-for="n in Math.ceil(g.lines.length/500)" :key="n" type="button" @click="choose(g.id,g.lines.slice((n-1)*500,n*500))">
                选择 {{g.id}} · 第 {{n}} 批（{{g.lines.slice((n-1)*500,n*500).length}} 行）
              </button>
            </div>
            <p v-if="numbers.length">待复核行号 {{numbers.join('、')}}</p>
          </details>
          <p>仅勾选上述来源直接支持的记录，上方为默认来源，展开所选行可单独指定多个候选来源。已选 {{numbers.length}} / 500 行</p>
          <details v-for="(row,index) in records.slice(page*10,page*10+10)" :key="section+':'+(page*10+index)">
            <summary><label><input type="checkbox" v-model="numbers" :value="page*10+index+1">第 {{page*10+index+1}} 行 · {{row.name||row.code||row.series_id||row.thscode||'查看原文'}}</label></summary>
            <p v-if="!choices[page*10+index].length">未匹配到可用来源，请检查日期、原始引用与收盘采集时间。</p>
            <div v-for="source in choices[page*10+index]" :key="source.id">
              <label><input type="checkbox" :checked="overrides[page*10+index+1]?.includes(source.id)"
                :disabled="!numbers.includes(page*10+index+1)" @change="toggle(page*10+index+1,source.id)">
                候选 {{source.id}} · {{source.reason}} · {{source.tool}} · {{stamp(source.acquired_at)}}</label>
            </div>
            <p>
              <span v-if="!numbers.includes(page*10+index+1)">本行未勾选</span>
              <span v-else-if="issue(page*10+index+1)">本行未采用 · {{issue(page*10+index+1)}}</span>
              <span v-else>本行拟采用 {{chosen(page*10+index+1).join('、')}}</span>
              <button v-if="overrides[page*10+index+1]" type="button" @click="delete overrides[page*10+index+1]">恢复默认来源</button></p>
            <dl class="values"><template v-for="g in [...groupFields(row,section).values()]" :key="g.key">
              <dt :title="g.fields.join(' / ')">{{fieldLabel(g.key)}}</dt>
              <dd><GroupedValue :group="g" :row="row"/>
                <details v-if="g.fields.length>1&&!g.conflict&&!g.incomplete"><summary>查看同义字段原值</summary>
                  <div v-for="field in g.fields" :key="field"><code>{{field}}</code> · {{row[field]}}</div>
                </details>
              </dd>
            </template></dl>
          </details>
          <button type="button" :disabled="!page" @click="page--">上一组</button>
          <button type="button" :disabled="(page+1)*10>=records.length" @click="page++">下一组</button>
          <p v-if="!complete" role="alert">有 {{invalid.length}} 行未采用来源，请核对第 {{invalid.slice(0,10).join('、')}}{{invalid.length>10?'…':''}} 行的用途、日期、引用和价格口径。</p>
          <p v-if="numbers.length>500" role="alert">每批最多 500 行，请减少选择。</p>
          <details v-else-if="numbers.length">
            <summary>逐行差异预览 · 共 {{numbers.length}} 行</summary>
            <div class="table-scroll capped"><table>
              <thead><tr><th>行号 / 记录</th><th>拟绑定来源</th><th>原始值 → 修订值</th></tr></thead>
              <tbody><tr v-for="r in reviewRows" :key="r.n">
                <td>第 {{r.n}} 行 · {{r.row.name||r.row.code||r.row.thscode||fieldLabel(section)}}
                  <button type="button" @click="page=Math.floor((r.n-1)/10)">定位</button></td>
                <td>{{r.problem?'未采用':chosen(r.n).join('、')}}</td>
                <td v-if="r.problem">{{r.problem}}</td>
                <td v-else-if="!r.fields.length">无变化</td>
                <td v-else><div v-for="k in r.fields" :key="k">
                  {{fieldLabel(k)}} · <ArchiveValue :field="k" :value="r.row[k]"/> →
                  <span v-if="k==='source_ids'">{{chosen(r.n).join('、')}}</span>
                  <ArchiveValue v-else :field="k" :value="r.after[k]"/>
                </div></td>
              </tr></tbody>
            </table></div>
          </details>
          <label class="line"><input type="checkbox" v-model="reviewed"> 我已逐行核对原始证据，确认交易日、来源和记录内容均属实。</label>
          <button type="button" :disabled="!reviewed||!complete||!numbers.length||numbers.length>500" @click="build">生成修订稿并预检</button>
        </template>
      </template>
    </fieldset>
    <p v-if="error" role="alert">{{error}}</p>
    <div v-if="changes.length">本次拟修改 {{changes.length}} 行，请在下方核对预检结果后再确认。
      <div v-for="c in changes" :key="c.row">第 {{c.row}} 行 · {{c.fields.map(fieldLabel).join('、')}} {{c.source_ids?.join('、')}}</div>
    </div>
  </details>
</template>
<style scoped>
fieldset{border:0;padding:6px 0;min-width:0}details{margin:10px 0;overflow-wrap:anywhere}summary{cursor:pointer}.line{display:block;margin:8px 0}
.values{display:grid;grid-template-columns:minmax(80px,1fr) 3fr;gap:6px}.values dd{margin:0}.values dt{color:var(--muted)}
</style>
