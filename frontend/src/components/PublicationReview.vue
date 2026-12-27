<script setup lang="ts">
import {computed,ref,shallowRef,watch} from 'vue'
import {NButton} from 'naive-ui'
import {api} from '../api'
import {sessionTitle} from '../marketSessions'
import type {PublicationData, Slot} from '../publications'
import {alertAudit,archiveScope,reviewPeriod,reviewQueue,slotId,type Batch,type Reviews} from '../archiveReview'
const props=defineProps<{data:PublicationData;disabled:boolean}>()
const emit=defineEmits<{resolve:[slot:Slot];monitor:[];refresh:[]}>()
const results=shallowRef<Reviews>(new Map())
const failed=ref(false),loading=ref(false),again=ref(0)
const scanKey=computed(()=>archiveScope(props.data))
const alerts=computed(()=>alertAudit(props.data))
const queue=computed(()=>reviewQueue(props.data.rows,results.value))
const totals=computed(()=>{
  const rows=Array.from(results.value.values())
  return {ok:rows.filter(r=>r?.met).length,issue:rows.filter(r=>r&&!r.met).length,
    unreadable:rows.filter(r=>!r).length}
})
const filter=ref('')
const tasks=computed(()=>queue.value.filter(t=>!filter.value||t.action===filter.value))
watch([scanKey,again],async(_,__,cleanup)=>{
  let active=true
  cleanup(()=>{active=false})
  loading.value=true;failed.value=false;filter.value='';results.value=new Map()
  try{
    const rows=await reviewPeriod(props.data,url=>api<Batch>(url),()=>active)
    if(active&&rows)results.value=rows
  }catch{if(active)failed.value=true}
  finally{if(active)loading.value=false}
},{immediate:true})
</script>

<template>
  <section class="postcheck" aria-label="正式入库验收">
    <div class="bar">
      <strong>入库验收与处理清单</strong>
      <span role="status" v-if="loading">正在分批核对正式稿…</span>
      <span role="alert" v-else-if="failed">验收未完成，版本或数据可能已更新。请刷新记录并重新核对。</span>
      <span v-else-if="results.size">本期 {{results.size}} 份 · 达标 {{totals.ok}} · 待核对 {{totals.issue}} · 无法解析 {{totals.unreadable}}</span>
      <span v-else>本期暂无正式稿</span>
      <n-button size="tiny" :disabled="disabled||loading" @click="again++;emit('refresh')">重新核对</n-button>
    </div>
    <p class="muted small">按当前 Dot 严格模板复核各时段最新正式版本。入库成功不代表质量达标。每个时段优先处理迁移，计划待核对项另列。仅查看不会改写报告或发出通知。</p>
    <details v-if="queue.length" open>
      <summary>待处理 {{queue.length}} 项</summary>
      <label>筛选处理方式
        <select v-model="filter"><option value="">全部</option>
          <option v-for="kind in ['迁移核对','补报','复检修订','核对预约']" :key="kind" :value="kind">{{kind}}（{{queue.filter(t=>t.action===kind).length}}）</option>
        </select>
      </label>
      <div class="todo">
        <div v-for="t in tasks" :key="slotId(t.slot)" class="entry">
          <span>{{t.slot.trade_date}} · {{sessionTitle(t.slot.report_type)}} {{t.slot.version?'V'+t.slot.version:''}}</span>
          <span>{{t.note}}{{t.slot.missing_alert?' · 缺报告警未恢复':''}}</span>
          <n-button size="tiny" :disabled="disabled" @click="emit('resolve',t.slot)">{{t.action}}</n-button>
        </div>
        <p v-if="!tasks.length">此分类无待处理项</p>
      </div>
    </details>
    <details>
      <summary>计划、自动入库与缺报告警对照 · 本期未恢复 {{alerts.reduce((n,r)=>n+r.alerts,0)}} 组</summary>
      <p class="muted small">按交易日和时段匹配当前仍有效的缺报告警，重复告警合并。监控窗口与统计范围独立，投递失败等其他事件请到系统健康核对。</p>
      <div v-for="r in alerts" :key="r.id" class="rule">
        <b>{{r.title}}</b> · {{r.scope}} · {{r.monitored?'已监控':'未监控'}} · 曾自动入库 {{r.automatic}} 份 · 最新版自动入库 {{r.latest}} 份
        <div>未恢复 {{r.alerts}} 组 · 其中确认缺报 {{r.missing}}，计划待核对 {{r.unconfirmed}} <span v-if="r.days.length">（{{r.days.join('、')}}）</span></div>
        <div v-if="r.advice">{{r.advice}}</div>
      </div>
      <n-button size="tiny" @click="emit('monitor')">核对监控规则与历史</n-button>
    </details>
  </section>
</template>
<style scoped>
.postcheck {margin:14px 0;border-block:1px solid var(--border,#8795a544);padding:12px 0;overflow-wrap:anywhere}
.bar{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
summary{cursor:pointer;font-weight:600;padding:7px 0}
.todo{max-height:310px;overflow:auto;margin:6px 0}
.entry,.rule{padding:8px 0;border-bottom:1px solid #8795a533}
.entry{display:grid;grid-template-columns: minmax(215px,auto) 1fr auto;align-items:center;gap:8px}
@media(max-width:760px){.entry{grid-template-columns:1fr;justify-items:start;gap:4px}}
</style>
