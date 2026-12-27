<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NCard, NTag } from 'naive-ui'
import { sessionTitle } from '../marketSessions'
import type { ReportQuality } from '../api'
import { exportIdentity, type EvidenceIdentity } from '../repairTools'
import { repairRows, applicableMetric, verificationCoverage, percentage } from '../recheck'
import { reasonLabels, rowRanges } from '../qualityHints'
import { fieldLabel, qualityFieldLabel, qualityLabels } from '../sections'

const props = defineProps<{ quality: ReportQuality; identity:EvidenceIdentity }>()
const context=computed(()=>exportIdentity(props.identity))
const all=computed(()=>repairRows(props.quality))
const sectionFilter=ref(''), fieldFilter=ref(''), copied=ref('')
const sectionsWithIssues=computed(()=>Array.from(new Set(all.value.map(r=>r.section))))
const fields=computed(()=>Array.from(new Set(all.value.flatMap(r=>r.issues.map(i=>i.field)))))
const fixes=computed(()=>all.value.filter(r=>!sectionFilter.value||r.section===sectionFilter.value)
  .map(r=>({...r,issues:r.issues.filter(i=>!fieldFilter.value||i.field===fieldFilter.value)})).filter(r=>r.issues.length))
const prompt=computed(()=>['请只核对 '+context.value.report+' 的下列问题，行号从 1 开始。',
  '依据原始来源逐项提出更正和待确认项。不要猜测、覆盖旧版、自动发布或改写持仓。保留其他字段，修订前核对最新版本并严格预检。',
  ...fixes.value.map(r=>fieldLabel(r.section)+' 第 '+r.row+' 行 · '+r.issues.map(i=>qualityFieldLabel(i.field)+'（'+i.field+'） '+(reasonLabels[i.reason]||i.reason)).join('，'))].join('\n'))
async function copyPrompt(){
  try{await navigator.clipboard.writeText(prompt.value);copied.value='已复制'}
  catch{copied.value='请手动复制下方文本'}
}
const page=ref(0)
watch(fixes,()=>{page.value=0;copied.value=''})
watch(()=>props.quality,()=>{sectionFilter.value='';fieldFilter.value=''})
function exportRows(){
  const data={...context.value,session:props.quality.session,index_base:1,
    rows:fixes.value.map(r=>({...r,section_label:fieldLabel(r.section),
      issues:r.issues.map(i=>({...i,field_label:qualityFieldLabel(i.field),reason_label:reasonLabels[i.reason]||i.reason}))}))}
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
  a.download='financedesk-'+context.value.report+'-rows.json'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
const verification = computed(()=>verificationCoverage(props.quality))
const missing = computed(()=>(props.quality.exclusions||[]).filter(item=>item.missing_count))
function exportIssues(){
  const data = {...context.value,session:props.quality.session, warnings:props.quality.warnings, index_base:0, row_number_base:1,
    exclusions:(props.quality.exclusions??[]).map(e=>({...e,section_label:fieldLabel(e.section),field_label:qualityFieldLabel(e.field),reason_label:reasonLabels[e.reason]||e.reason,row_numbers:e.indices.map(i=>i+1),
      missing_row_numbers:(e.missing_indices??[]).map(i=>i+1)}))}
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
  const a=document.createElement('a')
  a.href=url
  a.download='financedesk-'+context.value.report+'-quality.json'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
const zero = computed(() => props.quality.preflight?.zero_usable || [])
const coverage = computed(() => {
  const s = props.quality.statistics
  const fraction = (key:'market_indices'|'sector_rankings'|'closes') => {
    if (!applicableMetric(props.quality,key)) return '不适用'
    const {usable, total} = s[key]
    if (!total) return '无样本'
    return usable + ' / ' + total + ' · ' + percentage(s[key])
  }
  const items = [['指数', fraction('market_indices')], ['板块', fraction('sector_rankings')]]
  if (props.quality.session==='post_market') items.push(['收盘价', fraction('closes')])
  items.push(['成交额', s.turnover ? '可用' : '不可用'],['净流入', s.net_inflow ? '可用' : '不可用'])
  return items
})
const sections = ['market_indices', 'sector_rankings'] as const
const aliases = computed(() => sections.reduce((sum,key) => sum+(props.quality.rows?.[key]?.alias_count ?? 0), 0))
function guidance(key:string) {
  const section = sections.find(s=>s===key)
  const reasons = section && props.quality.rows?.[section]?.reasons
  if (reasons && (reasons.unverified || reasons.unverified_source)) {
    return '请逐条核对核实状态、交易日及当天已核实的来源。仅填写数值和代码仍无法参与统计。'
  }
  return props.quality.preflight?.guidance[key]
}
function explain(code:string) {
  const [key,reason] = code.split('.')
  const row = sections.find(section=>key===section)
  const count = row && props.quality.rows?.[row]?.reasons[reason]
  return [fieldLabel(key), reasonLabels[reason] || code, count && count+' 条'].filter(Boolean).join(' · ')
}

</script>
<template>
  <n-card class="panel" size="small" title="日报质量与统计可用性">
    <template v-if="!quality.targets" #header-extra><n-tag size="small" :type="quality.warnings.length?'warning':'default'">模块核实率 {{percentage(verification)}}（{{verification.usable}} / {{verification.total}}）</n-tag></template>
    <template v-if="quality.targets">
      <details v-for="key in (['completeness','verified'] as const)" :key="key"
        :open="!quality.targets[key].met" class="goal">
        <summary>{{key==='completeness'?'模块完整度':'模块核实率'}} {{percentage(quality.targets[key])}}
          （{{quality.targets[key].usable}} / {{quality.targets[key].total}}）
          <strong v-if="quality.targets[key].minimum"> · 目标 ≥ {{quality.targets[key].minimum}}% · {{quality.targets[key].met?'已达到':'未达到'}}</strong>
        </summary>
        <p class="muted small">{{key==='completeness'?'内容为空':'尚未全部核实'}}的适用模块 · {{quality.targets[key].gaps.map(name=>fieldLabel(name)).join('、') || '无'}}</p>
      </details>
      <template v-for="(goal,key) in quality.targets.rows" :key="key">
        <div v-if="goal.minimum" class="goal">
          {{fieldLabel(key)}}可用率 {{percentage(goal)}}（{{goal.usable}} / {{goal.total}}）
          <strong> · 目标 ≥ {{goal.minimum}}% · {{goal.met?'已达到':'未达到'}}</strong>
          <p v-if="!goal.met">{{guidance(key)}}</p>
        </div>
      </template>
      <n-alert v-if="quality.targets.verified_empty?.length" type="warning">
        {{quality.targets.verified_empty.map(k=>fieldLabel(k)).join('、')}}已声明为已核实，但内容为空。请核对是否确实没有记录，必要时补充来源说明。
      </n-alert>
    </template>
    <details v-if="quality.preflight?.row_checks?.length || quality.preflight?.explicit_evidence?.length">
      <summary>统计预检与行级核实建议（从第 1 行起）</summary>
      <p v-for="r in quality.preflight.row_checks" :key="r.section+r.reason+r.field">{{fieldLabel(r.section)}} · {{qualityFieldLabel(r.field)}}，首处第 {{r.first_row}} 行，共 {{r.count}} 行。{{r.hint}}</p>
      <p v-for="r in quality.preflight.explicit_evidence" :key="r.section+r.field">{{fieldLabel(r.section)}} · 从第 {{r.first_row}} 行起共 {{r.count}} 行未单列{{qualityFieldLabel(r.field)}}。请据原始证据核实，旧稿兼容模块依据。</p>
    </details>
    <n-alert v-if="zero.length" type="warning" title="已有记录，但以下项目没有可统计的数据">
      <div v-for="key in zero" :key="key">{{ fieldLabel(key) }} · {{ guidance(key) }}</div>
      请对照下方字段和行号核实原始来源，再决定是否修订。未核实的记录请保留原状态。
    </n-alert>
    <div class="coverage"><div v-for="[label,value] in coverage" :key="label"><small class="muted">{{ label }}</small><strong>{{ value }}</strong></div></div>
    <p class="muted small">{{sessionTitle(quality.session)}} · 显示可统计条数 / 提交条数和可用率，收盘价按证券去重。{{quality.closing_archive?'仅正式盘后版本用于收盘估值与周月报。':'本报告不计入收盘估值与周月报。'}}</p>
    <p v-if="aliases" class="muted small">已兼容 {{ aliases }} 条使用其他涨跌幅字段的记录，归档原文保持不变。</p>
    <p v-if="sections.some(k=>quality.modules[k]==='partial')" class="muted small">部分核实的指数和板块只统计明确标注为已核实、日期与来源符合要求的记录。</p>
    <ul v-if="quality.warnings.length"><li v-for="code in quality.warnings" :key="code" :title="code">{{ explain(code) }}</li></ul>
    <details v-if="all.length">
      <summary>逐行修复清单 · {{fixes.length}} / {{all.length}} 条记录</summary>
      <div class="table-tools">
        <label>模块 <select v-model="sectionFilter"><option value="">全部</option><option v-for="s in sectionsWithIssues" :key="s" :value="s">{{fieldLabel(s)}}</option></select></label>
        <label>字段 <select v-model="fieldFilter"><option value="">全部</option><option v-for="f in fields" :key="f" :value="f">{{qualityFieldLabel(f)}} · {{f}}</option></select></label>
      </div>
      <details v-if="fixes.length"><summary>生成 AI 修复提示词 · 仅含筛选后的字段诊断</summary>
        <textarea style="width:100%" rows="5" aria-label="AI 修复提示词" readonly :value="prompt"></textarea>
        <button type="button" @click="copyPrompt">复制提示词</button> {{copied}}
      </details>
      <p v-else>没有同时符合两个条件的记录，请调整筛选。</p>
      <p class="small muted">同一模块的同一行合并展示。行号从 1 开始，单个对象为第 1 行。请按真实来源更正后重新预检，不自动填值或修改核实状态。</p>
      <button type="button" @click="exportRows" :disabled="!fixes.length">导出逐行清单</button>
      <section v-for="item in fixes.slice(page*10,page*10+10)" :key="item.section+item.row">
        <strong>{{fieldLabel(item.section)}} · 第 {{item.row}} 行</strong>
        <div v-for="(issue,i) in item.issues" :key="i" class="small">
          {{issue.missing?'缺少':'核对'}} <strong>{{qualityFieldLabel(issue.field)}}</strong> <code class="muted">{{issue.field}}</code> · {{reasonLabels[issue.reason]||issue.reason}}　{{issue.hint}}
        </div>
      </section>
      <div v-if="fixes.length>10"><button type="button" :disabled="!page" @click="page--">上一组</button>
        {{page+1}} / {{Math.ceil(fixes.length/10)}}
        <button type="button" :disabled="(page+1)*10>=fixes.length" @click="page++">下一组</button></div>
    </details>
    <details v-if="quality.exclusions?.length">
      <summary>查看排除原因、字段与行号（{{ quality.exclusions.length }} 组）</summary>
      <button type="button" @click="exportIssues">导出本报告核对清单</button> <span class="muted small">网页与 JSON 的 row_numbers 均从 1 开始，原始 indices 从 0 开始。</span>
      <p v-if="missing.length">其中 {{missing.length}} 组存在缺失项，建议先补齐来源和日期，再复核数值及单位。</p>
      <p class="muted small">行号按各模块原始顺序从 1 开始。同一行可有多个问题，独立报价与持仓核对分别判定。</p>
      <div class="table-scroll">
        <table>
          <thead><tr><th>模块</th><th>字段</th><th>排除原因</th><th>原始行号</th><th>核对与补全建议</th></tr></thead>
          <tbody>
            <tr v-for="item in quality.exclusions" :key="[item.section,item.field,item.reason].join('.')">
              <td :title="item.section">{{ fieldLabel(item.section) }}</td>
              <td>{{ qualityFieldLabel(item.field) }}<code class="muted">{{ item.field }}</code></td>
              <td :title="item.reason">{{ reasonLabels[item.reason] || item.reason }}</td>
              <td><div class="coordinates">{{ ['market_funds','market_sentiment'].includes(item.section) ? '模块整体' : rowRanges(item.indices) }}</div></td>
              <td class="actions"><div v-if="item.missing_count">缺失 {{item.missing_count}} 条{{ item.missing_indices?.length && !['market_funds','market_sentiment'].includes(item.section) ? ' · '+rowRanges(item.missing_indices) : '' }}</div>{{ item.hint || '请根据原始来源核对该字段。' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>
    <details v-if="quality.warnings.length">
      <summary>如何补全统计字段</summary>
      <p>指数填写市场与六位代码，板块可填写同花顺行业代码 thscode，也可使用唯一的 series_id。涨跌幅使用 pct_change、change_pct 或 price_change_ratio_pct，1.2 表示上涨 1.2%，多个字段必须一致。</p>
      <p>部分核实的模块需按行填写 verification_status 为 verified、交易日 trade_date 和来源列表 source_ids。只引用模块中当天已核实的来源。收盘统计另需当日收盘价 close 和未复权标记 price_basis=unadjusted。引用来源须在交易日北京时间 15:00 起至实际生成时取得，生成时间不得晚于归档时间。</p>
      <p>个股成交量可用 volume_shares，或使用 volume 并标明 volume_unit（股、份、手、万股或万份）。每手按 100 股或份换算。缺少依据时请勿推算成交量。</p>
      <p>资金范围可填沪深两市或沪深京三市。成交额按元填写，范围不同的金额分开统计。涨跌家数支持 advance_count / decline_count 或 up_count / down_count，同一指标有多个值时须一致。</p>
      <p class="muted small">同一行可能有多个问题。请先核实来源再提交修订版本，未确认的记录应保留原核验状态。</p>
    </details>
    <details><summary>查看各模块核实状态</summary>
      <dl class="facts"><template v-for="(value,key) in quality.modules" :key="key"><dt :title="key">{{ fieldLabel(key) }}</dt><dd :title="value">{{qualityLabels[value] || value}}</dd></template></dl>
    </details>
  </n-card>
</template>
<style scoped>
.coverage { display:grid;grid-template-columns:repeat(auto-fit,minmax(min(165px,100%),1fr));gap:10px }
.n-alert + .coverage { margin-top:12px }
.actions{white-space:normal;min-width:220px;max-width:360px;overflow-wrap:anywhere;line-height:1.6}
button{color:var(--accent);background:none;border:1px solid var(--border);padding:6px 10px;border-radius:6px;cursor:pointer}
.coordinates { max-height:9em; overflow:auto }
code { display:block; font-size:12px; white-space:normal; overflow-wrap:anywhere }
.coverage div { background:var(--bg);padding:10px 14px;border-radius:8px }
.goal{margin-top:10px}.goal strong{display:inline;font-size:inherit}
strong { display:block;font-size:17px;font-variant-numeric:tabular-nums }
summary { cursor:pointer }
ul { padding-left:20px }
details { margin-top:10px; overflow-wrap:anywhere }
details p, li { line-height:1.65 }
:deep(.n-card-header){ flex-wrap:wrap; gap:6px }
</style>
