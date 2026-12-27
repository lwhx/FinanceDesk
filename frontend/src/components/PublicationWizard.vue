<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import {proposal} from '../deliveryAudit'
import { api, ApiError } from '../api'
import { sessions, type MarketSession } from '../marketSessions'
import { deliveryMode, setDelivery, linkPlans, planScope, plansDiffer, planPreset, planChanges, wizardChecks, wizardDraft, type PublicationData } from '../publications'

type Impact = { changed:boolean; plans_changed:boolean; confirmation:string; expired:number; reports:number; trimmed:number; sending:number }
const props = defineProps<{data:PublicationData; disabled:boolean}>()
const emit = defineEmits<{cancel:[]; saved:[revision:string]}>()
const original = wizardDraft(props.data)
const draft = ref(wizardDraft(props.data))
const start = ref(props.data.today)
const busy = ref(false)
const issue = ref('')
const preview = ref<Impact>()
const confirmed = ref(false)
const stale = computed(()=>original.revision!==props.data.plans_revision ||
  original.settings_revision!==props.data.settings_revision)
const blocked = computed(()=>busy.value || props.disabled || stale.value)
const allDates = ref(false)
const different = computed(()=>plansDiffer(original.plans,draft.value.plans))
watch(different, value=>{ if (value) allDates.value=false })
const inferred = original.revision==='initial'
const confirmAll = computed(()=>inferred && !different.value && allDates.value)
const writePlans = computed(()=>different.value || confirmAll.value)
const estimate = computed(()=>planChanges(props.data.rows,draft.value.plans,writePlans.value))
const summaries = computed(()=>wizardChecks(draft.value,props.data,writePlans.value))
const channels = computed(()=>props.data.alert_channels?.map(x=>x==='telegram'?'Telegram':'Server酱').join('、'))
const choices = [
  {key:'monitor_sessions', label:'缺报检查'},
  {key:'alert_sessions', label:'缺报告警外发'},
  {key:'report_sessions', label:'Server酱 报告订阅'},
] as const

function preset(selected?:MarketSession[]) {
  if (selected) draft.value.plans = planPreset(draft.value.plans,selected,start.value)
  draft.value = linkPlans(draft.value,props.data)
}

function chatAndClose(){
  for(const s of sessions){
    if(s.id==='post_market'){
      const rule=draft.value.plans[s.id]
      rule.enabled=true
      rule.start_date=rule.start_date||props.data.diagnostics?.post_market?.mcp?.first_day||start.value||props.data.today
      if(!draft.value.monitor_sessions.includes(s.id))draft.value.monitor_sessions.push(s.id)
    }else setDelivery(draft.value,s.id,'chat','',false)
  }
}
function back() {
  confirmed.value=false
  preview.value=undefined
  issue.value=''
}

async function next() {
  if (blocked.value || (preview.value && (!preview.value.changed || !confirmed.value))) return
  busy.value=true
  issue.value=''
  try {
    for (const {id} of sessions) draft.value.plans[id].start_date ||= null
    const body={...draft.value,confirm_all_dates:confirmAll.value}
    if (!preview.value) {
      const impact=await api<Impact>('/publications/wizard/preview',body)
      if (impact.plans_changed!==writePlans.value || typeof impact.changed!=='boolean') {
        issue.value='服务端计划与当前预览不符，请刷新并核对部署版本。'
        return
      }
      preview.value=impact
    } else {
      const result=await api<{plans_revision:string}>('/publications/wizard',
        {...body,confirmation:preview.value.confirmation})
      emit('saved',result.plans_revision)
    }
  } catch(e) {
    const previewing = !preview.value
    back()
    const detail = e instanceof ApiError ? e.detail : ''
    if (detail==='publication_settings_changed') issue.value='其他页面已修改设置。请取消并刷新记录后重新核对。'
    else if (detail==='publication_preview_changed') issue.value='队列或草稿已变动。请重新预览后确认。'
    else if (detail==='publication_serverchan_required') issue.value='新增报告订阅前，请在消息通知中启用 Server酱。'
    else if (detail==='publication_channel_required') issue.value='新增告警外发前，请在消息通知中配置可用通道。'
    else issue.value=previewing?'预览失败，请核对日期及通道后重试。':'未能确认保存结果，请刷新记录后核对。'
  } finally { busy.value=false }
}
</script>

<template>
  <form class="wizard" @submit.prevent="next">
    <strong>{{preview?'第二步 · 核对变更并确认':'第一步 · 选择计划、缺报检查和通知'}}</strong>
    <p class="small">只调整本地设置。起始日仅影响缺报统计，检查和订阅保存后立即生效。不会创建或撤销外部任务、站内预约，也不会补推历史报告。</p>
    <p v-if="!data.monitor_enabled" class="small">全局监控已关闭。需在系统健康中启用后才会检查缺报。</p>
    <p class="small">缺报告警通道为{{channels || '暂不可用'}}。报告订阅{{data.serverchan_state==='configured'?'使用 Server酱':'通道不可用'}}，沿用{{data.report_updates?'含修订版':'仅首版'}}设置。全局开关、凭据、其他告警与通知偏好保持不变。</p>
    <fieldset v-if="!preview" :disabled="blocked">
      <div class="actions">
        <label>统一起始日 <input class="archive-date" type="date" min="0001-01-01" max="9999-12-31" v-model="start" /></label>
        <n-button size="small" :disabled="blocked" @click="preset(['post_market'])">仅盘后联动</n-button>
        <n-button size="small" :disabled="blocked" @click="preset(sessions.map(s=>s.id))">全部时段联动</n-button>
        <n-button size="small" :disabled="blocked" @click="preset()">按勾选计划联动</n-button>
      </div>
      <p class="small muted">联动会按计划勾选可用的检查和通知，取消计划外时段的对应选择。未启用的服务保留原设置。修改计划后，起始日留空表示覆盖全部日期。</p>
      <div class="actions">
        <n-button size="small" :disabled="blocked" @click="chatAndClose">盘前和开盘仅聊天，盘后归档</n-button>
        <n-button size="small" :disabled="blocked" @click="proposal(data,draft,start)">按首次入库日期填充空白起始日</n-button>
      </div>
      <p class="small">以上仅填入草稿。盘后归档方案保留盘后订阅和告警偏好，开启盘后缺报检查，取消另外两个时段的归档、检查和订阅。首次 MCP 入库日期仅作建议，未入库时使用统一起始日。请对照任务实际生效日再确认。</p>
      <label v-if="inferred && !different" class="small"><input type="checkbox" v-model="allDates" /> 停止推断，明确将三个时段的全部历史交易日纳入计划</label>
      <p class="small">仅聊天会关闭该时段计划、检查、缺报告警和报告订阅。重新启用时请核对起始日。归档模式保留原缺报告警偏好。下方可继续单项调整。</p>
      <div class="grid">
        <section v-for="s in sessions" :key="s.id">
          <b>{{s.title}} · {{s.time}}（北京）</b>
          <label>交付方式
            <select :aria-label="s.title+'交付方式'" :value="deliveryMode(draft,s.id)"
              @change="setDelivery(draft,s.id,($event.target as HTMLSelectElement).value,start,data.serverchan_state==='configured')">
              <option disabled value="custom">自定义组合</option>
              <option value="chat">仅聊天交付（不检查入库）</option>
              <option value="archive">正式归档并检查缺报</option>
              <option value="notify" :disabled="data.serverchan_state!=='configured'">正式归档并订阅 Server酱</option>
            </select>
          </label>
          <label><input type="checkbox" v-model="draft.plans[s.id].enabled" /> 纳入计划</label>
          <label>起始日 <input class="archive-date" type="date" min="0001-01-01" max="9999-12-31"
            :aria-label="s.title+'起始日'" :disabled="!draft.plans[s.id].enabled" v-model="draft.plans[s.id].start_date" /></label>
          <n-button v-if="data.diagnostics?.[s.id]?.mcp?.first_day" size="tiny" :disabled="!draft.plans[s.id].enabled||blocked"
            @click="draft.plans[s.id].start_date=data.diagnostics?.[s.id]?.mcp?.first_day||null">使用首次正式 MCP 投递日 {{data.diagnostics?.[s.id]?.mcp?.first_day}}</n-button>
          <label v-for="item in choices" :key="item.key">
            <input type="checkbox" :value="s.id" :aria-label="s.title+item.label" v-model="draft[item.key]"
              :disabled="(item.key==='monitor_sessions' && !data.monitor_enabled)
                || (item.key==='alert_sessions' && !channels && !original.alert_sessions.includes(s.id))
                || (item.key==='report_sessions' && data.serverchan_state!=='configured' && !original.report_sessions.includes(s.id))" />
            {{item.label}}
          </label>
        </section>
      </div>
    </fieldset>
    <div v-else aria-live="polite">
      <p v-if="!preview.changed">设置未修改，无需保存。</p>
      <n-alert v-if="inferred && writePlans" type="warning">首次保存明确计划将停止推断。纳入计划且未填起始日的时段将统计全部历史交易日。</n-alert>
      <p v-if="!writePlans">计划未修改。{{data.start_date}} 至 {{data.end_date}} 仍为缺报 {{estimate.previous}} 个时段，待核对 {{estimate.unconfirmed}} 个。</p>
      <p v-else>{{data.start_date}} 至 {{data.end_date}} 当前缺报 {{estimate.previous}} 个时段，待核对 {{estimate.unconfirmed}} 个。保存后缺报 {{estimate.planned}} 个，计划外空档 {{estimate.outside}} 个，起始日前空档 {{estimate.historical}} 个。</p>
      <div class="grid">
        <section v-for="s in summaries" :key="s.id">
          <b>{{s.title}}</b>
          <div>统计范围 · {{planScope(original.plans[s.id],inferred)}} → {{planScope(draft.plans[s.id],inferred && !writePlans)}}</div>
          <div v-for="item in choices" :key="item.key">
            {{item.label}} · {{original[item.key].includes(s.id)?'开':'关'}} → {{draft[item.key].includes(s.id)?'开':'关'}}
          </div>
          <div class="small muted">缺报检查（站点） · {{s.check}}</div>
          <div v-if="s.issues.length" class="small">{{s.issues.join('，')}}</div>
        </section>
      </div>
      <p>将停止 {{preview.expired}} 条通知的后续发送，其中报告 {{preview.reports}} 条。另有 {{preview.trimmed}} 条合并告警将移除退订内容。</p>
      <n-alert type="warning" v-if="preview.sending">涉及 {{preview.sending}} 条发送中的通知，已发出的请求无法撤回。</n-alert>
      <label v-if="preview.changed"><input type="checkbox" v-model="confirmed" :disabled="blocked" /> 我已核对计划、检查、外发订阅和队列影响，确认应用上述变更</label>
    </div>
    <n-alert v-if="stale || issue" type="warning">{{stale?'配置已更新，请取消后重新打开向导。':issue}}</n-alert>
    <div class="actions">
      <n-button size="small" type="primary" attr-type="submit" :disabled="blocked || (!!preview && (!preview.changed || !confirmed))" :loading="busy">
        {{preview?'确认保存联动设置':'预览联动变更'}}
      </n-button>
      <n-button v-if="preview" size="small" :disabled="busy" @click="back">返回修改</n-button>
      <n-button size="small" :disabled="busy" @click="emit('cancel')">取消</n-button>
    </div>
  </form>
</template>

<style scoped>
.wizard{border-top:1px solid var(--border);padding-top:12px;line-height:1.7}
fieldset{border:0;min-width:0;padding:0;margin:0}
.actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:12px}
.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:12px 0}
.grid section{padding:10px 12px;border-radius:8px;background:var(--bg)}
label{display:block;max-width:100%}
input,select{max-width:100%}select{display:block;padding:5px;color:inherit;background:var(--bg)}
@media(max-width:990px){.grid{grid-template-columns:1fr}}
</style>
