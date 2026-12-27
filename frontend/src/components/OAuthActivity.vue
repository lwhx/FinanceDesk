<script setup lang="ts">
import { scopeDiff,scopeLabel, oauthErrorLabel, compareGrant, type McpTool } from '../mcpScopes'
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { NCard, NAlert, NButton } from 'naive-ui'
import { api } from '../api'
import { stamp } from '../monitor'

import ToolActivity from './ToolActivity.vue'
import {permissionRows,nextAccessStep,jointReview,protocolHint,aligned,recheckAccess,deadline,type Usage} from '../accessCheck'
interface Grant {
  usage?:Usage
  scopes?:string[]
  last_access_scopes?:string[]|null; last_access_expires?:number|null
  active_access?:{scopes:string[];count:number;latest_expiry:number}[]
  ref:string; issued:number|null; refreshed:number|null; access:number|null
  refresh_expires:number|null; access_expires:number|null
}
interface Activity {
  grants:Grant[]
  events:{ id:number; event:string; grant_ref:string|null; occurred_at:number; error_code:string|null }[]
  server_time:number; refresh_count:number; failure_count:number
  consecutive_failures:number; expired:boolean; expiring:boolean; expiring_count:number
}
const props=defineProps<{tools:McpTool[];active?:boolean;target:string[];saved?:string[]}>()
const url='/settings/mcp/oauth'
const data=ref<Activity>()
const now=ref(0)
const before=ref<string[]|null>(null)
const ready=computed(()=>props.active&&aligned(props.saved,props.target))
const until=ref(0)
const watching=computed(()=>!!before.value&&ready.value&&now.value<until.value&&!newReviews.value.some(r=>r.complete))
function begin(){
  if(!data.value||!ready.value)return
  before.value=data.value.grants.map(g=>g.ref)
  until.value=now.value+300
}
watch([()=>props.saved?.join(' '),()=>props.active,ready],()=>{before.value=null})
function focus(){if(watching.value)void load()}
const reviews=computed(()=>(data.value?.grants??[]).map(g=>({g,...jointReview(g,props.saved??[],props.tools,now.value)})))
const newReviews=computed(()=>reviews.value.filter(r=>before.value&&!before.value.includes(r.g.ref)))
const busy=ref(false)
const error=ref('')
const coverage=computed(()=>data.value?.grants.map(g=>({grant:g, delta:g.scopes?.length?scopeDiff(g.scopes,props.target):null, comparison:compareGrant(props.tools,g.scopes),
  last:compareGrant(props.tools,g.last_access_scopes??undefined),
  groups:g.active_access?.map(row=>({...row,match:compareGrant(props.tools,row.scopes)}))}))??[])
let timer:number, sync:number, clockOffset=0
const names:Record<string,string>={
  configured:'生成密钥',disabled:'停用',issued:'授权发放',refreshed:'刷新成功',
  refresh_failed:'刷新失败',revoked:'已撤销',expired:'刷新过期',access:'最近访问',
}
function remaining(at:number|null){
  if(!at)return '—'
  let seconds=at-now.value
  if(seconds<=0)return '已过期'
  const days=Math.floor(seconds/86400)
  seconds%=86400
  return (days?days+' 天 ':'')+[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(x=>String(x).padStart(2,'0')).join(':')
}
async function load(){
  if(busy.value)return
  busy.value=true
  try{
    data.value=await api<Activity>(url+'/activity')
    now.value=data.value.server_time
    clockOffset=now.value-Math.floor(Date.now()/1000)
    error.value=''
  }catch {data.value=undefined;error.value='读取授权记录失败，请刷新。'}
  finally{busy.value=false}
}
async function revoke(ref:string){
  if(!window.confirm('撤销这次授权及其全部令牌？该连接需要重新授权。'))return
  busy.value=true
  try{await api(url+'/grants/'+ref+'/revoke',{})}
  catch {error.value='未能撤销，请刷新授权状态。';return}
  finally{busy.value=false}
  await load()
}
onMounted(()=>{ void load();timer=window.setInterval(()=>{now.value=Math.floor(Date.now()/1000)+clockOffset},1000);let ticks=0
  sync=window.setInterval(()=>{ticks++;if(!document.hidden&&(watching.value||ticks%12===0))void load()},5000)
  window.addEventListener('focus',focus) })
onBeforeUnmount(()=>{ clearInterval(timer);clearInterval(sync);window.removeEventListener('focus',focus) })
</script>
<template>
  <n-card id="oauth-tools" class="panel" title="OAuth 续期记录">
    <template #header-extra><n-button size="small" :loading="busy" @click="load">刷新状态</n-button></template>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="data">
      <n-alert v-if="data.expired" type="error">刷新期限已过，请重新授权。</n-alert>
      <n-alert v-else-if="data.expiring" type="warning">所有授权的刷新期限均在 7 天内，请检查连接。</n-alert>
      <n-alert v-else-if="data.expiring_count" type="warning">有 {{data.expiring_count}} 项授权的刷新期限不足 7 天，请核对相应连接。</n-alert>
      <p>刷新成功 <strong>{{data.refresh_count}}</strong> 次 · 失败 {{data.failure_count}} 次 · 连续失败 {{data.consecutive_failures}} 次</p>
      <n-alert v-if="data.consecutive_failures" type="warning">最近刷新异常 · {{oauthErrorLabel(data.events.find(e=>e.event==='refresh_failed')?.error_code||'')}}。请展开授权事件核对时间，检查客户端凭据和申请范围。授权失效时须重新连接。</n-alert>
      <section>
        <h3>ChatGPT 授权与客户端诊断</h3>
        <p class="muted small">分别核对每个连接。重新获取目录会开始新一轮验收。预检通过不会消除旧协议告警。正式投递须在预检后以同一权限、完整参数和严格门槛新增或修订正式稿。测试、重复投递及失败不计。此处验证连接能力，稿件一致性和通知结果需另行核对。</p>
        <n-alert v-if="!active||!reviews.length" type="warning">{{!active?'OAuth 尚未启用':'暂无实际授权'}}。保存默认权限后还需在客户端连接。</n-alert>
        <n-alert v-for="r in reviews" :key="r.g.ref" :type="!active||!r.complete?'warning':'success'" :show-icon="false">
          <strong>{{r.g.ref.slice(0,8)}} · {{active?r.reason:'连接已停用'}}</strong>
          <p>已保存目标 {{r.required??'未知'}} 个工具 · 授权上限 {{r.granted??'未知'}} · 最近目录实际返回 {{r.seen??'暂无'}}。{{protocolHint(r.g.usage)}}<br v-if="active"><b v-if="active">联合验收 · {{r.detail}}</b></p>
          <ol v-if="active" class="stages" aria-label="按同一授权逐项核对">
            <li v-for="stage in r.stages" :key="stage.name">{{stage.name}} · <strong>{{stage.status}}</strong></li>
          </ol>
          <p v-if="active"><a href="#contract-review">核对客户端版本与字段</a></p>
          <p v-if="active"><strong>下一步</strong> · {{ready?nextAccessStep(r.g,saved??[],tools,now):'请先核对并保存所需默认权限'}}</p>
          <p v-if="r.g.usage?.protocol_warning" role="alert">
            此授权累计 {{r.g.usage.protocol_warning.count}} 次提交缺少协议参数，最近为 {{stamp(r.g.usage.protocol_warning.time)}}。缺项 {{r.g.usage.protocol_warning.missing.join('、')}}。严格预检和正式入库分开核对。
          </p>
          <details class="coverage" :open="!!saved?.length&&!aligned(r.g.scopes,saved)">
            <summary>权限逐项对照 · {{r.g.ref.slice(0,8)}}</summary>
            <p>按已保存目标核对。最近访问仅反映当次范围，访问令牌{{!r.g.last_access_expires?'有效期待确认':r.g.last_access_expires<=now?'已到期':'仍有效'}}。自动续期不会增加权限。</p>
            <div class="table-scroll"><table>
              <thead><tr><th>权限</th><th>已保存目标</th><th>原授权</th><th>最近访问</th><th>核对结果</th></tr></thead>
              <tbody><tr v-for="row in permissionRows(r.g,saved??[])" :key="row.code">
                <td>{{row.label}} <code>{{row.code}}</code></td><td>{{!saved?.length?'待确认':row.target?'需要':'未选'}}</td>
                <td>{{row.granted==null?'未知':row.granted?'已授权':'未授权'}}</td>
                <td>{{row.used==null?'未知':row.used?'包含':'未包含'}}</td>
                <td>{{!saved?.length?'目标待确认':row.action}}</td>
              </tr></tbody>
            </table></div>
          </details>
        </n-alert>
        <h3>ChatGPT 重新授权向导</h3>
        <ol>
          <li>启用连接，保存所需默认权限。已有连接继续保留原来的权限。</li>
          <li>保留原连接。若工具数量不足，先核对授权范围，再刷新客户端目录。若顶层参数只有 report、仅支持 daily_market 或缺少 is_test，请暂停投递，核对网关地址、桥接版本及客户端缓存。</li>
          <li>点击开始核对，保持本页打开。在 ChatGPT 的应用设置中找到 FinanceDesk 并重新授权。核对站点地址及同意页权限，范围不符先取消并检查客户端请求的权限。无需重置密钥。</li>
          <li>刷新客户端工具列表。有投递权限时，再用完整参数发起严格预检（dry_run=true），请显式传入测试标记、时段和五项目标。缺少字段时保留聊天交付并停止归档。</li>
          <li>确认旧任务已更新模板，保持原有授权范围与交付安排。等待下一次正常正式投递，在自动发布中心核对回执，无需为了验收试投。</li>
        </ol>
        <n-button size="small" :disabled="!ready||busy||!!error" @click="begin">{{before?'重新记录当前授权':'开始核对'}}</n-button>
        <p v-if="!ready">请先启用服务并保存目标权限。</p>
        <p v-else-if="before&&!error" role="status">{{recheckAccess(data.grants,before,target,now)}}</p>
        <div v-if="before&&ready&&!error" aria-live="polite">
          <p v-if="watching">已开启自动复核 · 页面可见时每 5 秒检查一次，返回窗口时立即检查。剩余 {{until-now}} 秒。</p>
          <p v-else-if="!newReviews.some(r=>r.complete)">快速核对已结束，可刷新状态继续比对原记录。</p>
          <n-button size="tiny" @click="before=null">结束核对</n-button>
          <p v-for="r in newReviews" :key="r.g.ref">新授权 {{r.g.ref.slice(0,8)}} · {{r.reason}} · {{r.detail}} · 返回 {{r.seen??'—'}} / 目标 {{r.required??'—'}} 个工具</p>
          <strong v-if="newReviews.some(r=>r.complete)">新授权适用阶段已通过。稿件及通知仍须核对回执。</strong>
        </div>
      </section>
      <section v-if="coverage.length">
        <h3>重新授权前核对</h3>
        <p>目标取自上方勾选项 · {{target.map(scopeLabel).join('、')||'尚未选择'}} · {{saved?.slice().sort().join()===target.slice().sort().join()?'已保存':'尚未保存'}}</p>
        <p v-for="{grant:g,delta} in coverage" :key="g.ref">
          <strong>{{g.ref.slice(0,8)}}</strong> · {{!g.refresh_expires||g.refresh_expires<=now?'需要重新授权':!active?'服务未启用':g.refreshed?'有续期成功记录':'等待客户端首次续期'}}
          <template v-if="delta"> · 需新增 {{delta.added.map(scopeLabel).join('、')||'无'}} · 原授权另有 {{delta.removed.map(scopeLabel).join('、')||'无'}}</template>
          <template v-else> · 授权范围未知</template>
        </p>
        <p class="muted">保存默认权限后，在 ChatGPT 连接设置重新授权，核对同意页。用新连接刷新工具并确认最近访问权限，再撤销不再需要的旧授权。修改默认值不会收回旧连接权限，无需重置客户端密钥。</p>
      </section>
      <div v-if="data.grants.length" class="table-scroll"><table>
        <thead><tr><th>授权标识</th><th>已授权范围</th><th>首次授权</th><th>最近访问</th><th>最近刷新</th><th>访问令牌剩余</th><th>刷新令牌剩余</th><th>操作</th></tr></thead>
        <tbody><tr v-for="g in data.grants" :key="g.ref">
          <td>{{g.ref.slice(0,8)}}</td><td><div v-for="s in g.scopes" :key="s">{{scopeLabel(s)}} <code class="muted small">{{s}}</code></div></td><td>{{stamp(g.issued)}}</td><td>{{stamp(g.access)}}</td><td>{{stamp(g.refreshed)}}</td>
          <td>{{remaining(g.access_expires)}}</td><td><strong v-if="g.refresh_expires&&g.refresh_expires>now&&g.refresh_expires-now<=604800">即将到期 · </strong>{{remaining(g.refresh_expires)}}</td>
          <td><n-button size="tiny" type="error" :disabled="busy" @click="revoke(g.ref)">撤销授权</n-button></td>
        </tr></tbody>
      </table></div>
      <p v-else class="muted">暂无可用授权。首次连接后显示令牌有效期。</p>
      <section v-if="coverage.length" class="coverage">
        <h3>OAuth 实际授权与工具目录</h3>
        <p class="muted">逐项按已授权范围核对，不合并多个连接。匹配数是授权上限，单次访问令牌可能请求更少权限，客户端缓存也可能尚未更新。</p>
        <n-alert v-if="active===false" type="warning">OAuth 当前未启用，以下范围仅供核对。</n-alert>
        <p v-if="!tools.length">暂未取得工具目录，请在上方重读服务端目录。</p>
        <template v-else v-for="{grant:g,comparison:c,last,groups} in coverage" :key="g.ref">
          <details v-if="c">
            <summary>授权 {{g.ref.slice(0,8)}} · 授权上限 {{c.matched.length}} / {{tools.length}} 个工具
              <span v-if="last"> · 最近访问匹配 {{last.matched.length}} 个</span>
              <span v-if="!g.refresh_expires||g.refresh_expires<=now"> · 无有效刷新令牌，请重新授权</span>
              <span v-else-if="!g.access_expires||g.access_expires<=now"> · 访问令牌待续期</span>
              <span v-if="c.gaps.length"> · 查看缺少的权限</span>
            </summary>
            <p>目标权限符合 {{target.filter(s=>s!=='offline_access'&&g.scopes?.includes(s)).length}} / {{target.filter(s=>s!=='offline_access').length}} · {{aligned(g.scopes,target)?'与目标一致':'请核对差异'}} · {{g.refresh_expires&&deadline(g.refresh_expires-now)||'查看上方有效期'}}</p>
            <ToolActivity :usage="g.usage"/>
            <template v-if="last">
              <p>最近访问使用 <code>{{g.last_access_scopes?.join('、')}}</code> · 令牌剩余 {{remaining(g.last_access_expires??null)}}<br>匹配工具 · <code>{{last.matched.join('、')||'无'}}</code></p>
              <p v-if="last.matched.length<c.matched.length">最近访问令牌的权限较窄。请核对客户端申请的权限，刷新工具目录不会扩大令牌权限。</p>
            </template>
            <p v-else>尚无可核对的访问权限记录，等待下次访问。</p>
            <template v-if="groups">
              <p v-if="!groups.length">当前无有效访问令牌。</p>
              <p v-for="row in groups" :key="row.scopes.join(' ')">
                上次检查时有效 {{row.count}} 枚 · <code>{{row.scopes.join('、')}}</code> · 最晚到期 {{stamp(row.latest_expiry)}} · 匹配 {{row.match?.matched.length??'未知'}} 个
              </p>
            </template>
            <p>授权上限内的工具 · <code>{{c.matched.join('、')||'无'}}</code></p>
            <template v-if="c.gaps.length">
              <p>只补所需工具对应的权限。保留仍需的原权限，在上方保存新连接默认权限后，到 ChatGPT 重新授权并核对授权页。保存默认值或自动续期都不会扩大现有授权。</p>
              <div class="table-scroll"><table>
                <thead><tr><th>尚未匹配的工具</th><th>最少还需的权限（同一行须全部具备）</th></tr></thead>
                <tbody><tr v-for="gap in c.gaps" :key="gap.missing.join(' ')">
                  <td><code>{{gap.tools.join('、')}}</code></td>
                  <td><div v-for="s in gap.missing" :key="s">{{scopeLabel(s)}} <code>{{s}}</code></div></td>
                </tr></tbody>
              </table></div>
            </template>
          </details>
          <p v-else>授权 {{g.ref.slice(0,8)}} · 权限信息不完整，暂无法核对。</p>
        </template>
      </section>
      <p class="muted small">北京时间 · 同一权限与有效期的最近访问每分钟最多更新一次 · 计数取当前密钥在最近 2,000 条事件中的记录。升级前未记录的时间显示为「—」。</p>
      <details v-if="data.events.length"><summary>最近 {{data.events.length}} 条授权事件</summary>
        <div class="table-scroll"><table><thead><tr><th>时间</th><th>事件</th><th>授权标识</th><th>错误详情</th></tr></thead>
          <tbody><tr v-for="e in data.events" :key="e.id">
            <td>{{stamp(e.occurred_at)}}</td><td :title="e.event">{{names[e.event]||e.event}}</td>
            <td>{{e.grant_ref?.slice(0,8)||'—'}}</td>
            <td v-if="e.error_code">{{oauthErrorLabel(e.error_code)}} <code class="small muted">{{e.error_code}}</code></td>
            <td v-else>—</td>
          </tr></tbody>
        </table></div>
      </details>
    </template>
  </n-card>
</template>

<style scoped>
#oauth-tools{scroll-margin-top:72px}
.stages{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(162px,100%),1fr));gap:6px;padding:0;list-style:none}
.stages li{border:1px solid currentColor;border-radius:5px;padding:6px;overflow-wrap:anywhere}
.coverage summary{cursor:pointer;padding:8px 0}
.coverage td{white-space:normal;overflow-wrap:anywhere;max-width:480px}
.coverage code{overflow-wrap:anywhere}
</style>
