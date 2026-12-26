<script setup lang="ts">
import { computed } from 'vue'
import { errorLabel, stamp } from '../monitor'
import { deliveryLabels, type DeliveryEvent } from '../publications'
const props=defineProps<{events:DeliveryEvent[]; timezone:string}>()
const emit=defineEmits<{open:[version:number]}>()
const versionCount=computed(()=>new Set(props.events.map(v=>v.version)).size)
const superseded=computed(()=>props.events.filter(v=>v.last_error==='report_superseded').length)
const failures=computed(()=>props.events.filter(v=>v.status==='failed').length)
</script>

<template>
  <details class="deliveries">
    <summary>Server酱通知记录 · {{versionCount}} 个版本 · {{events.filter(v=>v.id).length}} 批<span v-if="failures" class="warning"> · 曾失败 {{failures}} 批</span><span v-if="superseded"> · 新版受理后停止 {{superseded}} 批旧版重试</span></summary>
    <p class="small muted">按版本和批次从新到旧排列。失败记录会保留，补发仅限当前版本的最新失败批次。无记录时无法确认历史送达情况。</p>
    <div class="table-scroll"><table>
      <thead><tr><th>报告</th><th>批次</th><th>状态</th><th>请求次数</th><th>记录时间</th><th>结束时间</th></tr></thead>
      <tbody>
        <tr v-for="event in events" :key="event.version+'-'+(event.id??event.decision)">
          <td><button type="button" class="version" @click="emit('open',event.version)">V{{event.version}}</button></td>
          <td>{{event.id ? (event.decision==='retry'?'补发 #':'首发 #')+event.id : '—'}}</td>
          <td :class="{warning:event.status==='failed'}">{{deliveryLabels[event.status]||'状态未知'}}<small v-if="event.last_error"> · {{errorLabel(event.last_error)}}</small></td>
          <td>{{event.attempts??'—'}}</td>
          <td>{{stamp(event.created_at??null,timezone)}}</td><td>{{stamp(event.finished_at??null,timezone)}}</td>
        </tr>
      </tbody>
    </table></div>
  </details>
</template>

<style scoped>
.deliveries{margin:10px 0;border-top:1px solid var(--border);padding-top:10px}
summary{cursor:pointer}
.table-scroll{overflow:auto;max-height:290px}
.version{border:none;background:none;text-decoration:underline;color:var(--accent);cursor:pointer}
.warning{color:#ad352c}
.dark .warning{color:#ffa598}
td small{white-space:normal}
</style>
