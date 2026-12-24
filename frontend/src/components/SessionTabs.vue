<script setup lang="ts">
import { sessions, type MarketSession } from '../marketSessions'
import type { ReportIndex } from '../api'

const props = defineProps<{
  active: MarketSession
  rows?: ReportIndex[]
  busy?: boolean
  disabled?: boolean
}>()
const emit = defineEmits<{ select: [value: MarketSession] }>()
function status(id:MarketSession) {
  if (props.busy) return '查询中'
  const found = props.rows?.find(item=>item.report_type===id)
  return found ? 'V'+found.latest_version : '未归档'
}
</script>
<template>
  <div class="sessions" role="group" aria-label="报告时段（北京时间）">
    <button v-for="s in sessions" :key="s.id" type="button" :aria-label="s.title"
      :aria-pressed="active===s.id" :disabled="disabled" @click="emit('select',s.id)">
      <span>{{ s.time }}</span>
      <strong>{{ s.title }}</strong>
      <small v-if="rows" :class="{available:rows.some(r=>r.report_type===s.id)}">{{status(s.id)}}</small>
    </button>
  </div>
</template>
<style scoped>
.sessions { display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:0 0 14px }
.sessions button { min-width:0;display:flex;align-items:center;gap:10px;padding:13px 16px;
  background:var(--panel);border:1px solid var(--border);color:var(--text);border-radius:10px;
  text-align:left;line-height:1.45;transition:border-color .15s }
button[aria-pressed=true],button:focus-visible { outline:2px solid var(--accent);outline-offset:-2px;
  background:color-mix(in srgb,var(--accent) 7%,var(--panel)) }
button:hover { border-color:var(--accent) }
button:disabled { opacity:.7;cursor:wait }
span,small { color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums }
span { font-weight:600 }
strong { font-size:15px }
small { margin-left:auto }
.available { color:var(--accent);background:color-mix(in srgb,var(--accent) 10%,var(--panel));
  font-weight:650;padding:1px 9px;border-radius:12px }
@media(max-width:1100px) {
  .sessions { gap:6px }
  .sessions button { flex-direction:column;gap:3px;padding:8px 4px;text-align:center }
  small { margin-left:0 }
  strong { font-size:14px }
}
</style>
