<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { api, ApiError } from '../api'
import { catalogIssues, validPublicationSchema, validTools, type PublicationSchema } from '../mcpScopes'
import { stamp } from '../time'
import {reconcile} from '../business'
import PublicationWizard from './PublicationWizard.vue'
import PublicationQuality from './PublicationQuality.vue'
import { sessions, type MarketSession } from '../marketSessions'
import {deliveryPath,archiveQuality, gapBreakdown, plansDiffer, planPreset, planChanges, publicationChecks, type PublicationPlans, type PublicationData} from '../publications'

const props = defineProps<{ data:PublicationData; revision:string; disabled:boolean }>()
const emit = defineEmits<{open:[day:string,version:number,session:MarketSession];saved:[];monitor:[];notifications:[]}>()
const busy = ref(false)
const wizard = ref(false)
const draft = ref<PublicationPlans>()
const quickStart = ref('')
const reviewing = ref(false)
const allDates = ref(false)
const different = computed(()=>!!draft.value && plansDiffer(props.data.plans,draft.value))
watch(different, value=>{ if (value) allDates.value=false })
const writePlans = computed(()=>different.value || (props.revision==='initial' && allDates.value))
const estimate = computed(()=>draft.value && planChanges(props.data.rows,draft.value,writePlans.value))
const preview = computed(()=>draft.value && publicationChecks({...props.data,plans:draft.value,
  plans_revision:writePlans.value?'draft':props.revision}))

function preset(ids: MarketSession[]) {
  if (draft.value && ids.length) draft.value=planPreset(draft.value,ids,quickStart.value)
}
const base = ref('')
const issue = ref('')
const message = ref('')
const changed = computed(()=>!!draft.value && base.value!==props.revision)
const summary = computed(()=>publicationChecks(props.data).map(s=>({
  ...s, trace:reconcile(props.data,s.id), path:deliveryPath(props.data,s.id), activity:props.data.diagnostics?.[s.id],
  gaps:gapBreakdown(props.data.rows.filter(row=>row.report_type===s.id)),
})))
const capability = ref('正在核对本站工具目录…')
onMounted(async()=>{
  try {
    const {tools,publication_schema} = await api<{tools:unknown;publication_schema?:PublicationSchema}>('/settings/mcp/catalog')
    if (!validTools(tools)) throw new Error()
    capability.value = !validPublicationSchema(publication_schema) || catalogIssues(tools).some(issue=>issue.includes('publish_daily_report'))
      ? '本站发布工具与本版预检参数或权限要求不一致，请在 MCP 工具目录核对。'
      : '本站发布工具支持预检和质量门槛。'
  } catch {
    capability.value = '未能读取本站工具目录，预检能力待核对。'
  }
})
const attention = computed(()=>summary.value.filter(s=>s.issues.length).length)

function edit() {
  base.value=props.revision
  quickStart.value=props.data.today
  reviewing.value=false
  allDates.value=false
  draft.value=JSON.parse(JSON.stringify(props.data.plans))
  issue.value=message.value=''
}
const savedRevision = ref('')
function wizardSaved(revision:string) {
  wizard.value=false
  savedRevision.value=revision
  message.value='联动设置已保存，正在更新统计。'
  emit('saved')
}
watch([()=>props.revision,()=>props.data.settings_revision],([revision])=>{
  if (!draft.value) message.value=revision===savedRevision.value?'设置已保存，统计已更新。':''
})
async function next() {
  if(!draft.value || busy.value || changed.value || props.disabled) return
  if (!reviewing.value) {reviewing.value=true;return}
  if (!writePlans.value) return
  const plans=Object.fromEntries(sessions.map(({id})=>{
    const rule=draft.value![id]
    return [id,{enabled:rule.enabled,start_date:rule.start_date||null}]
  }))
  busy.value=true
  issue.value=''
  try {
    const saved=await api<{plans_revision:string}>('/publications/plans',{revision:base.value,plans,confirm_all_dates:!different.value && allDates.value})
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
      <span class="small muted">外部任务是否启用需在客户端确认。可用联动设置向导逐时段选择仅聊天、只归档或归档并推送，预览后再保存。</span>
      <span class="small muted">三时段配置自检 · {{attention}} 个时段待核对 · {{data.timezone}}</span>
      <div class="bar links" v-if="!draft && !wizard">
        <n-button v-if="data.settings_revision && data.monitor_sessions && data.alert_sessions" size="small" type="primary"
          :disabled="disabled" @click="wizard=true;message=''">联动设置向导</n-button>
        <n-button size="small" :disabled="disabled" @click="edit">快速设置计划</n-button>
        <n-button size="small" @click="emit('notifications')">设置报告订阅</n-button>
        <n-button size="small" @click="emit('monitor')">查看缺报告警规则</n-button>
      </div>
    </div>
    <div class="compare">
      <section v-for="s in summary" :key="s.id">
        <div class="bar">
          <strong>{{s.title}} · {{s.time}}（北京）</strong>
          <span class="small" :class="s.issues.length?'attention':'muted'">{{s.issues.length?'待核对':s.planned?s.path.receipt?'本地配置齐全':'仅归档，未订阅':'计划外'}}</span>
        </div>
        <dl>
          <template v-if="data.timezone!=='Asia/Shanghai' && s.localPlan"><dt>预计投递（站点）</dt><dd>{{s.localPlan}}</dd></template>
          <dt>统计范围</dt><dd>{{s.scope}}</dd>
          <dt>交付方式</dt><dd>{{s.path.mode}}</dd>
          <dt>最近归档与回执</dt><dd>{{s.path.last}}</dd>
          <dt>任务证据</dt><dd>{{s.path.task}}</dd>
          <dt>交付来源</dt><dd>{{s.path.source}}</dd>
          <dt>建议操作</dt><dd>{{s.path.next}}</dd>
          <dt>报告推送</dt><dd>{{s.report}}</dd>
          <dt>缺报检查（站点）</dt><dd>{{s.check}}</dd>
          <dt>新告警推送</dt><dd>{{s.alert}}</dd>
        </dl>
        <div v-if="s.activity" class="evidence small">
          <strong>任务与归档对照</strong>
          <p>最新版本自动入库 {{s.trace.automatic}} / {{s.trace.archived}} 份 · 平台受理 {{s.trace.accepted}} 份</p>
          <p>Server酱 · {{s.trace.push}}。当前订阅不追溯历史，平台受理后请核对微信。</p>
          <details v-if="s.trace.items.length"><summary>逐日对照任务、最新归档来源与回执</summary>
            <p v-for="i in s.trace.items" :key="i.day">
              <strong>{{i.day}}</strong> · {{i.task}} · {{i.archive}} · {{i.receipt}}
              <span v-if="i.prior&&!i.accepted">（其他版本有受理记录）</span>
              <n-button v-if="i.version" size="tiny" @click="emit('open',i.day,i.version,s.id)">查看归档</n-button>
            </p>
            <p>只对照同一日期、时段与版本。预约信息来自本站，无法证明外部任务是否执行。</p>
          </details>
          <p v-if="s.deliveryHint" class="attention">{{s.deliveryHint}}</p>
          <p>所选期间缺报 {{s.gaps.missing}} · 待核对 {{s.gaps.unconfirmed}}</p>
          <p>站内预约 · {{s.activity.running ? '执行中' : s.activity.appointment_at!=null ? '下次尝试 '+stamp(s.activity.appointment_at,data.timezone) : '无进行中的预约'}}</p>
          <p v-if="s.activity.mcp">最近 MCP 入库 · {{s.activity.mcp.trade_date}} V{{s.activity.mcp.version}}<br>{{stamp(s.activity.mcp.at,data.timezone)}}<br><span class="muted" v-if="revision==='initial'">首次入库报告日 {{s.activity.mcp.first_day}}</span></p>
          <p v-else>暂无 MCP 正式入库记录</p>
          <template v-if="s.activity.latest">
            <p>最新正式稿 ·
              <n-button text type="primary" size="small" @click="emit('open',s.activity.latest.trade_date,s.activity.latest.version,s.id)">
                {{s.activity.latest.trade_date}} V{{s.activity.latest.version}}
              </n-button>
            </p>
            <p :class="{attention:!s.activity.latest.quality?.met}">{{archiveQuality(s.activity.latest.quality)}}</p>
            <PublicationQuality v-if="s.activity.latest.quality" :check="s.activity.latest.quality" />
          </template>
          <p v-else>暂无正式稿可复核</p>
        </div>
        <ul v-if="s.issues.length" class="small attention">
          <li v-for="problem in s.issues" :key="problem">{{problem}}</li>
        </ul>
      </section>
    </div>
    <p v-if="data.diagnostics" class="muted small">{{capability}}外部 Dot 任务及客户端参数需在发布端核对。预检不留投递记录，正式入库也无法证明执行过预检。没有提交记录时，请在发布端核对任务是否运行、是否因质量门槛停止。</p>
    <p v-if="data.diagnostics" class="muted small">预约和最近入库按全站记录展示。MCP 入库只计新增正式版本。最新正式稿按报告日期选取，含网页导入和站内定时。按当前 Dot 模板复核，要求无警告或排除项，开盘和盘后指数、板块可用率均至少 1%，盘后另要求收盘价可用率至少 1%。</p>
    <p class="muted small">自检按站点日期 {{data.today}} 和当前设置计算。发布计划只影响缺报统计，外部任务仍需在发布端设置并核对执行记录。报告推送仅支持 Server酱，实际受理情况见下方通知记录。</p>
    <p class="muted small" v-if="revision==='initial'">当前按各时段首次正式 MCP 入库的报告日推断起点。此前或从未入库时，只将当日有未取消预约或正式自动提交记录的空档计为缺报，其余空档待核对。仅改检查或订阅会保留推断。</p>
    <p v-if="message" role="status">{{message}}</p>
    <PublicationWizard v-if="wizard" :data="data" :disabled="disabled" @cancel="wizard=false" @saved="wizardSaved" />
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
        <p class="small">修改计划后，勾选时段从起始日当天开始统计，留空覆盖全部日期。取消勾选会将该时段全部超期空缺列为计划外空档。不会创建或停止外部任务、站内预约或告警。</p>
        <label v-if="revision==='initial' && !different" class="small"><input type="checkbox" v-model="allDates" /> 停止推断，明确将三个时段的全部历史交易日纳入计划</label>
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
        <p v-if="!writePlans">计划未修改，统计范围和待核对时段保持不变，无需保存。</p>
        <p v-else-if="revision==='initial'" class="attention">首次保存明确计划将停止推断。纳入计划且未填起始日的时段将统计全部历史交易日。</p>
        <p v-if="writePlans">{{data.start_date}} 至 {{data.end_date}} 内，当前缺报 {{estimate.previous}} 个时段，待核对 {{estimate.unconfirmed}} 个。保存后缺报 {{estimate.planned}} 个，计划外空档 {{estimate.outside}} 个，起始日前空档 {{estimate.historical}} 个。仅计算已知交易日，不会删除报告。</p>
        <div v-for="s in preview" :key="s.id">
          <b>{{s.title}}</b> · {{s.scope}}
          <span v-if="s.issues.length" class="attention"> · {{s.issues.join('，')}}</span>
        </div>
        <p class="small muted">这里只保存统计计划。请在外部发布端单独设置任务，按需在「消息通知」订阅报告，在「系统健康」配置缺报检查。站内预约保持不变。</p>
      </section>
      <n-alert v-if="issue || changed" type="warning">{{changed?'计划已变更，载入最新设置会替换当前编辑内容。':issue}}</n-alert>
      <div class="bar">
        <n-button v-if="changed" size="small" :disabled="busy || disabled" @click="edit">载入最新计划</n-button>
        <n-button v-else size="small" type="primary" attr-type="submit" :disabled="disabled || (reviewing && !writePlans)" :loading="busy">{{reviewing?'保存计划':'核对计划'}}</n-button>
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
.evidence{margin-top:10px;border-top:1px solid var(--border);padding-top:8px}
.compare ul{padding-left:18px;margin:8px 0 0;line-height:1.65}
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
