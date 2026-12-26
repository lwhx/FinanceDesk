<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, ApiError } from '../api'
import { sessions, type MarketSession } from '../marketSessions'
import {planPreset, planPreview, sessionSettings, type PublicationPlans, type PublicationData} from '../publications'

const props = defineProps<{ data:PublicationData; revision:string; disabled:boolean }>()
const emit = defineEmits<{saved:[];monitor:[];notifications:[]}>()
const busy = ref(false)
const draft = ref<PublicationPlans>()
const quickStart = ref('')
const reviewing = ref(false)
const estimate = computed(()=>draft.value && planPreview(props.data.rows,draft.value))
const preview = computed(()=>draft.value && sessions.map(session=>({
  ...session, ...sessionSettings({...props.data,plans:draft.value!},session.id),
})))

function preset(ids: MarketSession[]) {
  if (draft.value && ids.length) draft.value=planPreset(draft.value,ids,quickStart.value)
}
const base = ref('')
const issue = ref('')
const message = ref('')
const changed = computed(()=>!!draft.value && base.value!==props.revision)
const summary = computed(()=>sessions.map(s=>({...s,...sessionSettings(props.data,s.id)})))
const outside = computed(()=>summary.value.filter(s=>s.outside).map(s=>s.title))
const unsubscribed = computed(()=>summary.value.filter(s=>s.unsubscribed).map(s=>s.title))

function edit() {
  base.value=props.revision
  quickStart.value=props.data.today
  reviewing.value=false
  draft.value=JSON.parse(JSON.stringify(props.data.plans))
  issue.value=message.value=''
}
const savedRevision = ref('')
watch(()=>props.revision,revision=>{
  if (!draft.value) message.value=revision===savedRevision.value?'计划已保存，统计已更新。':''
})
async function next() {
  if(!draft.value || busy.value || changed.value || props.disabled) return
  if (!reviewing.value) {reviewing.value=true;return}
  const plans=Object.fromEntries(sessions.map(({id})=>{
    const rule=draft.value![id]
    return [id,{enabled:rule.enabled,start_date:rule.start_date||null}]
  }))
  busy.value=true
  issue.value=''
  try {
    const saved=await api<{plans_revision:string}>('/publications/plans',{revision:base.value,plans})
    savedRevision.value=saved.plans_revision
    draft.value=undefined
    message.value='计划已保存，正在更新统计。'
    emit('saved')
  } catch(e) {
    if (e instanceof ApiError && e.detail==='publication_plans_changed') {
      issue.value='计划已在其他页面修改。请按刷新记录，再载入最新计划。'
    } else issue.value='未能确认计划保存结果，请刷新记录后核对。'
  } finally {
    busy.value=false
  }
}
</script>

<template>
  <section class="plans">
    <div class="bar">
      <strong>发布计划与通知</strong>
      <span class="small muted">当前设置 · 缺报截止时间按 {{data.timezone}}</span>
      <div class="bar links" v-if="!draft">
        <n-button size="small" :disabled="disabled" @click="edit">快速设置计划</n-button>
        <n-button size="small" @click="emit('notifications')">设置报告订阅</n-button>
        <n-button size="small" @click="emit('monitor')">查看缺报告警规则</n-button>
      </div>
    </div>
    <div class="compare">
      <section v-for="s in summary" :key="s.id">
        <strong>{{s.title}}</strong>
        <dl>
          <dt>统计范围</dt><dd>{{s.scope}}</dd>
          <dt>报告推送</dt><dd>{{s.report}}</dd>
          <dt>缺报检查</dt><dd>{{s.check}}</dd>
          <dt>新告警推送</dt><dd>{{s.alert}}</dd>
        </dl>
      </section>
    </div>
    <p class="muted small">发布计划只影响缺报统计，不会创建投递任务或变更告警。报告推送仅支持 Server酱，通道配置不代表历史送达。</p>
    <p class="attention" v-if="outside.length">{{outside.join('、')}} 当前不在统计计划内，仍启用了缺报检查。请按需调整监控规则。</p>
    <p class="attention" v-if="unsubscribed.length && data.serverchan_state==='configured'">计划内的{{unsubscribed.join('、')}}未订阅，归档后不会推送报告。</p>
    <p class="muted small" v-if="revision==='initial'">尚未设置计划，默认统计三个时段的全部交易日。</p>
    <p v-if="message" role="status">{{message}}</p>
    <form v-if="draft" @submit.prevent="next">
      <template v-if="!reviewing">
        <strong>第一步 · 选择投递时段和实际起始日</strong>
        <div class="presets bar">
          <label>统一起始日 <input class="archive-date" type="date" min="0001-01-01" max="9999-12-31" v-model="quickStart" /></label>
          <n-button attr-type="button" size="small" @click="preset(['post_market'])">仅盘后</n-button>
          <n-button attr-type="button" size="small" @click="preset(sessions.map(s=>s.id))">全部时段</n-button>
          <n-button attr-type="button" size="small" :disabled="!data.report_sessions.length" @click="preset(data.report_sessions)">按已订阅时段</n-button>
        </div>
        <p class="small muted">点击快捷选项会将统一起始日填入所选时段。也可直接逐项编辑下方计划。</p>
        <p class="small">起始日当天计入计划，留空表示不限制起始日。取消勾选会将该时段全部超期空缺列为历史空档。设置只改变统计范围，不会创建或停止外部任务、站内预约或告警。</p>
        <div class="rules">
          <div v-for="session in sessions" :key="session.id">
            <label><input type="checkbox" :disabled="busy" v-model="draft[session.id].enabled" /> {{session.title}}</label>
            <label>起始日 <input class="archive-date" type="date" min="0001-01-01" max="9999-12-31" :aria-label="session.title+'起始日'"
              :disabled="busy || !draft[session.id].enabled" v-model="draft[session.id].start_date" /></label>
          </div>
        </div>
      </template>
      <section v-else-if="estimate" class="review" aria-live="polite">
        <strong>第二步 · 核对统计变化</strong>
        <p>{{data.start_date}} 至 {{data.end_date}} 内，计划内缺报从 {{estimate.previous}} 个时段变为 {{estimate.planned}} 个，历史空档 {{estimate.historical}} 个。仅计算已知交易日，不会删除报告。</p>
        <div v-for="s in preview" :key="s.id">
          <b>{{s.title}}</b> · {{s.scope}}
          <span v-if="s.outside" class="attention"> · 缺报检查仍在运行</span>
          <span v-if="s.unsubscribed" class="attention"> · 未订阅报告</span>
        </div>
        <p class="small muted">这里只保存统计计划。请在外部发布端单独设置任务，按需在「消息通知」订阅报告，在「系统健康」配置缺报检查。站内预约保持不变。</p>
      </section>
      <n-alert v-if="issue || changed" type="warning">{{changed?'计划已变更，载入最新设置会替换当前编辑内容。':issue}}</n-alert>
      <div class="bar">
        <n-button v-if="changed" size="small" :disabled="busy || disabled" @click="edit">载入最新计划</n-button>
        <n-button v-else size="small" type="primary" attr-type="submit" :disabled="disabled" :loading="busy">{{reviewing?'保存计划':'核对计划'}}</n-button>
        <n-button v-if="reviewing && !changed" size="small" :disabled="busy" attr-type="button" @click="reviewing=false">返回修改</n-button>
        <n-button size="small" :disabled="busy" @click="draft=undefined">取消</n-button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.plans{border:1px solid var(--border);border-radius:8px;padding:12px;margin:12px 0}
.plans p{margin:6px 0}
form{border-top:1px solid var(--border);margin-top:12px;padding-top:12px}
.presets,.review{margin:10px 0;line-height:1.8}
.presets label,.presets input{max-width:100%}
.bar,.rules,.rules>div{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.links{margin-left:auto}
.compare{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:12px 0}
.compare section{border-radius:8px;background:var(--bg);padding:10px 12px;min-width:0}
.compare dl{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;margin:6px 0 0;font-size:13px}
.compare dt{color:var(--muted)}
.compare dd{margin:0;text-align:right}
.attention{color:#a44826}
.dark .attention{color:#ffa598}
@media(max-width:990px){.compare{grid-template-columns:1fr}.links{margin-left:0}}
.rules{margin:12px 0;gap:16px}
.rules>div{padding:10px;background:var(--bg);border-radius:6px}
.rules label{max-width:100%}
.rules input{max-width:100%}
</style>
