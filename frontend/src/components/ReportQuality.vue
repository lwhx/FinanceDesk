<script setup lang="ts">
import { computed } from 'vue'
import { NCard, NTag } from 'naive-ui'
import { sessionTitle } from '../marketSessions'
import type { ReportQuality } from '../api'
import { labels, qualityLabels } from '../sections'

const props = defineProps<{ quality: ReportQuality }>()
const coverage = computed(() => {
  const s = props.quality.statistics
  const fraction = (counts: { usable:number; total:number }) => counts.total ? counts.usable + ' / ' + counts.total : '无数据'
  const items = [['指数', fraction(s.market_indices)], ['板块', fraction(s.sector_rankings)]]
  if (props.quality.session==='post_market') items.push(['收盘价', fraction(s.closes)])
  items.push(['成交额', s.turnover ? '可用' : '不可用'],['净流入', s.net_inflow ? '可用' : '不可用'])
  return items
})
const messages: Record<string,string> = {
  missing_id: '缺少稳定标识，板块可填 series_id 或同花顺行业代码 thscode',
  duplicate_id: '标识重复，冲突行已排除',
  invalid_value: '日期不符或涨跌幅无效',
  missing_scope: '请填写 market_scope 声明统计范围',
  unverified: '只有已核实的同日数据可用于统计',
  wrong_day: '记录日期与交易日不符',
  invalid_turnover: '成交额缺失、格式无效或两个成交额字段冲突',
  invalid_net_inflow: '净流入金额、口径或核实状态不满足统计条件',
  missing: '缺少同日已核实的未复权收盘价',
  conflict: '同一证券存在不同收盘价',
  invalid: '持仓数量、日期或核实状态不满足核对条件',
}
function explain(code:string) {
  const [key,reason] = code.split('.')
  return [labels[key] || '收盘价', messages[reason] || code].join(' · ')
}
</script>
<template>
  <n-card class="panel" size="small" title="日报质量与统计可用性">
    <template #header-extra><n-tag size="small" :type="quality.warnings.length?'warning':'default'">{{quality.counts.verified||0}} / {{Object.keys(quality.modules).length}} 项已核实</n-tag></template>
    <div class="coverage"><div v-for="[label,value] in coverage" :key="label"><small class="muted">{{ label }}</small><strong>{{ value }}</strong></div></div>
    <p class="muted small">{{sessionTitle(quality.session)}} · 按本时段来源声明检查字段。{{quality.closing_archive?'仅正式盘后版本用于收盘估值与周月报。':'本报告不计入收盘估值与周月报。'}}</p>
    <ul v-if="quality.warnings.length"><li v-for="code in quality.warnings" :key="code">{{ explain(code) }}</li></ul>
    <details><summary>查看各模块核实状态</summary>
      <dl class="facts"><template v-for="(value,key) in quality.modules" :key="key"><dt>{{ labels[key] }}</dt><dd>{{qualityLabels[value]}}</dd></template></dl>
    </details>
  </n-card>
</template>
<style scoped>
.coverage { display:grid;grid-template-columns:repeat(auto-fit,minmax(92px,1fr));gap:10px }
.coverage div { background:var(--bg);padding:10px 14px;border-radius:8px }
strong { display:block;font-size:17px;font-variant-numeric:tabular-nums }
summary { cursor:pointer }
ul { padding-left:20px }
</style>
