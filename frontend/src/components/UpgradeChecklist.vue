<script setup lang="ts">
import { ref, computed, shallowRef, watch, onBeforeUnmount } from 'vue'
import { NButton, NCard } from 'naive-ui'
import { api } from '../api'
import { acceptance, type Destination, type Probes } from '../acceptance'
import type { Build, Runtime } from '../deployment'
import { stamp } from '../time'

const props=defineProps<{server:Runtime|null;web:Build;checking:boolean;home:boolean;timezone:string}>()
const emit=defineEmits<{refresh:[];go:[id:string];settings:[tab:string];calendar:[year?:number]}>()
const results=shallowRef<Probes>({})
const busy=ref(true)
const summary=computed(()=>acceptance(props.web,props.server,results.value))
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
watch(()=>[props.server,props.checking] as const,async ([server,checking])=>{
  const n=++sequence
  busy.value=true
  if(checking)return
  if(!server){results.value={};busy.value=false;return}
  const [center,catalog,review]=await Promise.all([
    api<Probes['center']>('/publications?days=7').catch(()=>undefined),
    api<Probes['catalog']>('/settings/mcp/catalog').catch(()=>undefined),
    api<Probes['review']>('/report-recheck?limit=1&summary=true').catch(()=>undefined),
  ])
  if(n===sequence){results.value={center,catalog,review};busy.value=false}
},{immediate:true})
onBeforeUnmount(()=>{sequence++})
</script>

<template>
  <n-card size="small" class="panel acceptance">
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
      </div>
      <details :open="!home||nOK!==summary.checks.length">
        <summary>查看检查范围</summary>
        <div class="line"><span v-for="c in summary.checks" :key="c.title" :class="{issue:!c.ok}">{{c.title}} · {{c.ok?'通过':'待核对'}}</span></div>
        <p class="muted small">核对版本、数据库迁移、完整工具目录与权限声明、服务端近 7 天共 21 个时段及最新一份复检摘要。客户端授权、外部定时任务、消息实际送达及异机恢复需另行验证。</p>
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
