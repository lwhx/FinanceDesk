<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, type ReportQuality } from '../api'
import { sessionTitle, type MarketSession } from '../marketSessions'
import QualityDetails from './ReportQuality.vue'

type Entry = {
  trade_date: string
  report_type: MarketSession
  version: number
  quality: ReportQuality | null
}
type Page = { items: Entry[]; more: boolean }

const props = withDefaults(defineProps<{ startDate?: string; endDate?: string; reportType?: string }>(), {
  startDate: '', endDate: '', reportType: 'all',
})
const emit = defineEmits<{ open: [day: string, version: number, session: MarketSession] }>()
const size = 10
const page = ref(0)
const result = shallowRef<Page>()
const busy = ref(false)
const issue = ref('')
const scope = computed(() => [
  props.reportType === 'all' ? '全部时段' : sessionTitle(props.reportType),
  props.startDate || props.endDate ? (props.startDate || '最早') + ' 至 ' + (props.endDate || '最新') : '全部日期',
].join(' · '))
let sequence = 0

function reset() {
  sequence++
  page.value = 0
  result.value = undefined
  busy.value = false
  issue.value = ''
}
watch(() => [props.startDate, props.endDate, props.reportType], reset)

async function run(target: number) {
  if (busy.value || target < 0) return
  if (props.startDate && props.endDate && props.startDate > props.endDate) {
    issue.value = '开始日期不能晚于结束日期。'
    return
  }
  const id = ++sequence
  const q = new URLSearchParams({ report_type: props.reportType, limit: String(size), offset: String(target * size) })
  if (props.startDate) q.set('start_date', props.startDate)
  if (props.endDate) q.set('end_date', props.endDate)
  busy.value = true
  issue.value = ''
  try {
    const data = await api<Page>('/report-recheck?' + q)
    if (sequence !== id) return
    page.value = target
    result.value = data
  } catch {
    if (sequence === id) issue.value = result.value
      ? '复检失败，仍显示上一次结果。请稍后重试。'
      : '复检失败，请检查筛选条件及服务状态后重试。'
  } finally {
    if (sequence === id) busy.value = false
  }
}

function fraction(count: { total: number; usable: number }) {
  return count.total ? count.usable + ' / ' + count.total : '无数据'
}
</script>

<template>
  <section class="recheck" aria-label="历史报告质量复检" :aria-busy="busy">
    <div class="line">
      <strong>历史报告质量复检</strong>
      <span class="muted small">{{ scope }}</span>
      <n-button size="small" :loading="busy" @click="run(page)">{{ result ? '复检本页' : '开始复检' }}</n-button>
      <n-button v-if="result" size="small" :disabled="busy" @click="reset">收起结果</n-button>
    </div>
    <p class="muted small">按当前筛选条件，每页重新解析 {{ size }} 份正式报告的最新版本。保留原文和版本，不触发通知。</p>
    <n-alert v-if="issue" type="error">{{ issue }}</n-alert>
    <template v-if="result">
      <p v-if="!result.items.length" role="status" class="muted">当前页没有符合条件的正式报告。</p>
      <p v-else role="status" class="small">本页共 {{ result.items.length }} 份，以下为可用条数 / 总条数。</p>
      <article v-for="row in result.items" :key="row.trade_date + row.report_type + row.version">
        <div class="line">
          <strong>{{ row.trade_date }} · {{ sessionTitle(row.report_type) }} V{{ row.version }}</strong>
          <n-button v-if="row.quality" size="tiny" @click="emit('open', row.trade_date, row.version, row.report_type)">查看日报</n-button>
        </div>
        <template v-if="row.quality">
          <div class="line numbers small">
            <span>指数 {{ fraction(row.quality.statistics.market_indices) }}</span>
            <span>板块 {{ fraction(row.quality.statistics.sector_rankings) }}</span>
            <span v-if="row.report_type === 'post_market'">收盘价 {{ fraction(row.quality.statistics.closes) }}</span>
          </div>
          <details>
            <summary>{{ row.quality.warnings.length ? '查看 ' + row.quality.warnings.length + ' 条提示' : '查看核实状态' }}</summary>
            <QualityDetails :quality="row.quality" />
          </details>
        </template>
        <p v-else role="alert">此版本无法解析，请核对历史归档或备份。</p>
      </article>
      <div v-if="page || result.more" class="pager">
        <n-button size="small" :disabled="!page || busy" @click="run(page-1)">复检上一页</n-button>
        <span>第 {{ page + 1 }} 页</span>
        <n-button size="small" :disabled="!result.more || busy" @click="run(page+1)">复检下一页</n-button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.recheck { background:var(--panel); padding:12px; margin:12px 0; border:1px solid var(--border); border-radius:10px }
.line { display:flex; flex-wrap:wrap; align-items:center; gap:8px 16px }
.numbers { margin:6px 0; font-variant-numeric:tabular-nums }
article { border-top:1px solid var(--border); padding:12px 0 }
summary { color:var(--accent); cursor:pointer; padding:4px 0 }
p { margin:8px 0 }
</style>
