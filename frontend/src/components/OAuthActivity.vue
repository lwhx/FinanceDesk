<script setup lang="ts">
import { scopeLabel, oauthErrorLabel } from '../mcpScopes'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { NCard, NAlert, NButton } from 'naive-ui'
import { api } from '../api'
import { stamp } from '../monitor'

interface Grant {
  scopes?:string[]
  ref:string; issued:number|null; refreshed:number|null; access:number|null
  refresh_expires:number|null; access_expires:number|null
}
interface Activity {
  grants:Grant[]
  events:{ id:number; event:string; grant_ref:string|null; occurred_at:number; error_code:string|null }[]
  server_time:number; refresh_count:number; failure_count:number
  consecutive_failures:number; expired:boolean; expiring:boolean; expiring_count:number
}
const url='/settings/mcp/oauth'
const data=ref<Activity>()
const now=ref(0)
const busy=ref(false)
const error=ref('')
let timer:number, sync:number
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
    error.value=''
  }catch {error.value='读取授权记录失败，请刷新。'}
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
onMounted(()=>{ void load();timer=window.setInterval(()=>now.value++,1000);sync=window.setInterval(load,60000) })
onBeforeUnmount(()=>{ clearInterval(timer);clearInterval(sync) })
</script>
<template>
  <n-card class="panel" title="OAuth 续期记录">
    <template #header-extra><n-button size="small" :loading="busy" @click="load">刷新状态</n-button></template>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <template v-if="data">
      <n-alert v-if="data.expired" type="error">刷新期限已过，请重新授权。</n-alert>
      <n-alert v-else-if="data.expiring" type="warning">所有授权的刷新期限均在 7 天内，请检查连接。</n-alert>
      <n-alert v-else-if="data.expiring_count" type="warning">有 {{data.expiring_count}} 项授权的刷新期限不足 7 天，请核对相应连接。</n-alert>
      <p>刷新成功 <strong>{{data.refresh_count}}</strong> 次 · 失败 {{data.failure_count}} 次 · 连续失败 {{data.consecutive_failures}} 次</p>
      <div v-if="data.grants.length" class="table-scroll"><table>
        <thead><tr><th>授权标识</th><th>已授权范围</th><th>首次授权</th><th>最近访问</th><th>最近刷新</th><th>访问令牌剩余</th><th>刷新令牌剩余</th><th>操作</th></tr></thead>
        <tbody><tr v-for="g in data.grants" :key="g.ref">
          <td>{{g.ref.slice(0,8)}}</td><td><div v-for="s in g.scopes" :key="s">{{scopeLabel(s)}} <code class="muted small">{{s}}</code></div></td><td>{{stamp(g.issued)}}</td><td>{{stamp(g.access)}}</td><td>{{stamp(g.refreshed)}}</td>
          <td>{{remaining(g.access_expires)}}</td><td><strong v-if="g.refresh_expires&&g.refresh_expires>now&&g.refresh_expires-now<=604800">即将到期 · </strong>{{remaining(g.refresh_expires)}}</td>
          <td><n-button size="tiny" type="error" :disabled="busy" @click="revoke(g.ref)">撤销授权</n-button></td>
        </tr></tbody>
      </table></div>
      <p v-else class="muted">暂无可用授权。首次连接后显示令牌有效期。</p>
      <p class="muted small">北京时间 · 最近访问每分钟最多更新一次 · 计数取当前密钥在最近 2,000 条事件中的记录。升级前未记录的时间显示为「—」。</p>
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
