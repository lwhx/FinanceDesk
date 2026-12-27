<script setup lang="ts">
import {calendarFocus} from '../calendarAudit'
import {beijingToday} from '../portfolio'
import WindowPicker from './WindowPicker.vue'
import {windowDays} from '../publicationWindow'
import { ref, computed, shallowRef, watch, onBeforeUnmount } from 'vue'
import { NButton, NCard } from 'naive-ui'
import { api } from '../api'
import {businessRows} from '../business'
import { acceptance, type Destination, type Probes } from '../acceptance'
import {backupStatus,clientStatus,deliveryStatus,type Connection,type Activity,type BackupState} from '../readiness'
import type { Build, Runtime } from '../deployment'
import {sessionTitle} from '../marketSessions'
import { stamp } from '../time'

const props=defineProps<{server:Runtime|null;web:Build;checking:boolean;home:boolean;timezone:string}>()
const emit=defineEmits<{refresh:[];go:[id:string];settings:[tab:string];calendar:[year?:number]}>()
const results=shallowRef<Probes>({})
const busy=ref(true)
const focusYear=computed(()=>calendarFocus(results.value.center,beijingToday()))
const summary=computed(()=>acceptance(props.web,props.server,results.value,windowDays.value))
const backup=shallowRef<BackupState>(),oauth=shallowRef<Connection>(),access=shallowRef<Activity>()
const extra=computed(()=>{
  const b=backupStatus(backup.value),client=clientStatus(oauth.value,access.value,results.value.catalog?.tools??[])
  const delivery=deliveryStatus(results.value.center)
  return [
    {title:'ChatGPT 授权与协议',action:'mcp',...client,ok:client.ok&&!!client.joint},
    {title:'备份与恢复（'+b.label+'）',action:'backup',ok:b.ok,note:[b.local,b.drill,b.remote,b.restore,b.offsite].join(' · ')},
    {title:'任务与订阅',action:'publications',...delivery},
  ] as const
})
const operations=computed(()=>{
  const d=results.value.center
  return d&&Array.isArray(d.rows)&&Array.isArray(d.report_sessions)?businessRows(d):[]
})
const acceptanceRows=computed(()=>{
  const r=results.value.review?.items?.[0]
  const q=r?.quality
  const slots=results.value.center?.diagnostics
  const candidate=r&&slots?.[r.report_type]?.latest
  const assessed=candidate&&candidate.trade_date===r?.trade_date&&candidate.version===r.version?candidate.quality:null
  const preview=results.value.catalog?.last_preview
  const receipts=results.value.center?.rows?.filter(row=>row.delivery?.status==='accepted')??[]
  return [
    ['投递预检',preview?.success&&preview.strict?stamp(preview.at)+' · '+sessionTitle(preview.session)+(preview.test?' 测试稿':' 正式稿')+'严格预检通过':'暂无最近严格预检成功证据'],
    ['正式入库',slots&&Object.values(slots).some(s=>s?.mcp)?'有 MCP 入库记录，请逐时段核对日期':'未见正式 MCP 入库证据'],
    ['报告质量',!q?'待取得可解析报告':!assessed?'最新报告严格复核结果待确认':assessed.met?'当前版本通过模板复核，请另行核对原始证据':'最新稿未达模板门槛，请在数据治理中复检'],
    ['微信送达',receipts.length?'近 '+windowDays.value+' 天有 '+receipts.length+' 个时段最新版本已受理，请核对手机收件':'近 '+windowDays.value+' 天未见最新版本的受理证据'],
    ['恢复演练','核对备份校验时间，使用独立环境验证恢复'],
  ]
})
const expanded=ref(false)
const urgent=computed(()=>summary.value.todo.filter(t=>t.urgent).length)
const nOK=computed(()=>summary.value.checks.filter(c=>c.ok).length)
const names:Record<Destination,string>={monitor:'系统健康',publications:'发布中心',governance:'数据治理',mcp:'MCP 服务',test:'测试归档',backup:'备份与恢复',calendar:'日历维护'}
function go(action:Destination,year?:number){
  if(action==='calendar')emit('calendar',year)
  else if(action==='mcp'||action==='backup')emit('settings',action)
  else emit('go',action)
}
let sequence=0
watch(()=>[props.server,props.checking,windowDays.value] as const,async ([server,checking])=>{
  const n=++sequence
  busy.value=true
  if(checking)return
  if(!server){backup.value=access.value=oauth.value=undefined;results.value={};busy.value=false;return}
  const [center,catalog,review,b,c,a]=await Promise.all([
    api<Probes['center']>('/publications?days='+windowDays.value+'&diagnostics=true').catch(()=>undefined),
    api<Probes['catalog']>('/settings/mcp/catalog').catch(()=>undefined),
    api<Probes['review']>('/report-recheck?limit=1&summary=true').catch(()=>undefined),
    api<BackupState>('/backups/readiness').catch(()=>undefined),
    api<Connection>('/settings/mcp/oauth').catch(()=>undefined),
    api<Activity>('/settings/mcp/oauth/activity').catch(()=>undefined),
  ])
  if(n===sequence){backup.value=b;oauth.value=c;access.value=a;results.value={center,catalog,review};busy.value=false}
},{immediate:true})
onBeforeUnmount(()=>{sequence++})
</script>

<template>
  <n-card size="small" class="panel acceptance">
    <WindowPicker :disabled="busy"/>
    <div class="line">
      <strong>升级验收 · v{{web.version}}</strong>
      <span v-if="busy">正在核对本机服务…</span>
      <template v-else>
        <span :class="{issue:nOK!==summary.checks.length}">基础检查 {{nOK}} / {{summary.checks.length}}</span>
        <span v-if="server?.acceptance" class="muted small">{{stamp(server.acceptance.checked_at,timezone)}}（{{timezone}}）</span>
      </template>
      <n-button size="tiny" :loading="busy" @click="emit('refresh')">重新验收</n-button>
    </div>
    <template v-if="!busy">
      <div class="health">
        <button v-for="item in summary.health" :key="item.action" type="button" :class="item.level" @click="go(item.action)">
          <span class="line"><strong>{{item.title}}</strong><b>{{item.status}}</b></span>
          <span class="muted small">{{item.note}}</span>
          <span class="destination small">{{names[item.action]}} →</span>
        </button>
        <button v-for="item in extra" :key="item.title" type="button" :class="item.ok?'ok':'warn'" @click="go(item.action)">
          <span class="line"><strong>{{item.title}}</strong><b>{{item.ok?'有可核对记录':'待核对'}}</b></span>
          <span class="muted small">{{item.note}}</span><span class="destination small">{{names[item.action]}} →</span>
        </button>
      </div>
      <section v-if="operations.length" aria-label="业务可用性">
        <div class="line"><strong>业务可用性 · 近 {{windowDays}} 天</strong>
          <n-button size="tiny" @click="go('calendar',focusYear)">核对 {{focusYear}} 日历</n-button>
          <n-button size="tiny" @click="go('publications')">核对投递</n-button>
          <n-button size="tiny" @click="emit('settings','notify')">核对微信订阅</n-button>
          <n-button size="tiny" @click="go('governance')">补全行情与来源</n-button>
          <n-button v-if="server?.pending_tests?.versions" size="tiny" @click="go('test')">处理待迁移版本</n-button>
        </div>
        <div class="health">
          <button v-for="s in operations" :key="s.id" type="button" @click="go('publications')">
            <strong>{{s.title}} · {{s.latest?s.latest.day+' '+s.latest.archive:'本期暂无正式稿'}}</strong>
            <span :class="{issue:s.overdue}">正式稿 {{s.archived}} · 曾自动入库 {{s.ever}} · 最新版自动入库 {{s.automatic}} · 超期缺报 {{s.overdue}} · 计划待核对 {{s.unconfirmed}}</span>
            <span>{{s.scope}}</span><span>Server酱 · {{s.ability.label}} · 最新版受理 {{s.accepted}} 份</span>
          </button>
        </div>
      </section>
      <p v-if="operations.length" class="small muted">仅统计计划内已确认的超期缺报。计划待核对另列。告警由独立监控规则触发，可能包含待核对的时段。</p>
      <details :open="!home">
        <summary>端到端验收 · 基础检查通过后仍需核对配置和实际交付</summary>
        <p v-for="line in acceptanceRows" :key="line[0]"><strong>{{line[0]}}</strong> · {{line[1]}}</p>
        <p class="muted small">重新验收只读数据，不执行外部任务、不推送或恢复。客户端授权、报告预检和入库记录可能来自不同连接。</p>
      </details>
      <details :open="!home||nOK!==summary.checks.length">
        <summary>查看检查范围</summary>
        <div class="line"><span v-for="c in summary.checks" :key="c.title" :class="{issue:!c.ok}">{{c.title}} · {{c.ok?'通过':'待核对'}}</span></div>
        <p class="muted small">核对版本、数据库迁移、完整工具目录与权限声明、服务端近 {{windowDays}} 天共 {{windowDays*3}} 个时段及最新一份复检摘要。客户端授权、外部定时任务、消息实际送达及异机恢复需另行验证。</p>
      </details>
      <div v-if="home && summary.todo.length">
        <div class="line task">
          <strong :class="{issue:urgent}">优先处理 {{urgent}} · 常规提醒 {{summary.todo.length-urgent}}</strong>
          <n-button v-if="summary.todo.length>1" size="tiny" :aria-expanded="expanded" @click="expanded=!expanded">{{expanded?'收起':'查看全部'}}</n-button>
        </div>
        <div v-for="item in (expanded?summary.todo:summary.todo.slice(0,1))" :key="item.title" class="line task">
          <span><strong v-if="item.urgent" class="issue">优先 · </strong>{{item.title}}</span>
          <n-button size="tiny" @click="go(item.action,item.year)">{{names[item.action]}}</n-button>
        </div>
      </div>
      <p v-else-if="home" class="muted small">当前检查范围内暂无待办。</p>
    </template>
  </n-card>
</template>
<style scoped>
.acceptance{overflow-wrap:anywhere}
.health{display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));margin:10px 0}
.health button{display:flex;flex-direction:column;gap:4px;min-width:0;padding:10px;text-align:left;background:transparent;color:inherit;font:inherit;border:1px solid var(--border);border-radius:8px;cursor:pointer}
.health button:hover,.health button:focus-visible{border-color:var(--accent)}
.health .line{width:100%;justify-content:space-between}
.health .destination{color:var(--accent);margin-top:auto}
.health .ok b{color:var(--accent)}
.health .warn b{color:#bb7219}
.health .error b{color:#d05050}
.line{display:flex;align-items:center;flex-wrap:wrap;gap:6px 14px}
summary{cursor:pointer;margin:6px 0}
.task{justify-content:space-between;border-top:1px solid var(--border);padding:6px 0}
.issue{color:#b45a12;font-weight:600}
</style>
