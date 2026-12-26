<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, ApiError } from '../api'
import { sessions } from '../marketSessions'
import type { PublicationPlans } from '../publications'

const props = defineProps<{ plans:PublicationPlans; revision:string; disabled:boolean }>()
const emit = defineEmits<{saved:[]}>()
const busy = ref(false)
const draft = ref<PublicationPlans>()
const base = ref('')
const issue = ref('')
const message = ref('')
const changed = computed(()=>!!draft.value && base.value!==props.revision)
const summary = computed(()=>sessions.map(s=>{
  const rule=props.plans[s.id]
  return s.title+' '+(!rule.enabled?'未纳入':rule.start_date?rule.start_date+' 起':'全部日期')
}).join(' · '))

function edit() {
  base.value=props.revision
  draft.value=JSON.parse(JSON.stringify(props.plans))
  issue.value=message.value=''
}
watch(()=>props.revision,()=>{ if (!draft.value) message.value='' })
async function save() {
  if(!draft.value || busy.value || changed.value || props.disabled) return
  const plans=Object.fromEntries(sessions.map(({id})=>{
    const rule=draft.value![id]
    return [id,{enabled:rule.enabled,start_date:rule.start_date||null}]
  }))
  busy.value=true
  issue.value=''
  try {
    await api('/publications/plans',{revision:base.value,plans})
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
      <strong>计划范围</strong>
      <span class="muted small">{{summary}}</span>
      <n-button size="small" v-if="!draft" :disabled="disabled" @click="edit">设置计划</n-button>
    </div>
    <p class="muted small" v-if="revision==='initial'">尚未设置，默认统计三个时段的全部交易日。请按实际开始投递的日期调整。</p>
    <p v-if="message" role="status">{{message}}</p>
    <form v-if="draft" @submit.prevent="save">
      <p class="small">起始日当天计入计划，留空表示不限制起始日。取消勾选会将该时段全部超期空缺列为历史空档。设置只改变统计范围，不会创建或停止外部任务、站内预约或告警。</p>
      <div class="rules">
        <div v-for="session in sessions" :key="session.id">
          <label><input type="checkbox" :disabled="busy" v-model="draft[session.id].enabled" /> {{session.title}}</label>
          <label>起始日 <input class="archive-date" type="date" min="0001-01-01" max="9999-12-31" :aria-label="session.title+'起始日'"
            :disabled="busy || !draft[session.id].enabled" v-model="draft[session.id].start_date" /></label>
        </div>
      </div>
      <n-alert v-if="issue || changed" type="warning">{{changed?'计划已变更，载入最新设置会替换当前编辑内容。':issue}}</n-alert>
      <div class="bar">
        <n-button v-if="changed" size="small" :disabled="busy || disabled" @click="edit">载入最新计划</n-button>
        <n-button v-else size="small" type="primary" attr-type="submit" :disabled="disabled" :loading="busy">保存计划</n-button>
        <n-button size="small" :disabled="busy" @click="draft=undefined">取消</n-button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.plans{border:1px solid var(--border);border-radius:8px;padding:12px;margin:12px 0}
.plans p{margin:6px 0}
.bar,.rules,.rules>div{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.plans>.bar button{margin-left:auto}
.rules{margin:12px 0;gap:16px}
.rules>div{padding:10px;background:var(--bg);border-radius:6px}
.rules label{max-width:100%}
.rules input{max-width:100%}
</style>
