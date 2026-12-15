<script setup lang="ts">
import { computed,onMounted,onBeforeUnmount,ref } from 'vue'
import { NCard,NButton,NTag,NAlert } from 'naive-ui'
import { api } from '../api'
import MonitorSettings from './MonitorSettings.vue'
import { type MonitorStatus,channelLabels,stateLabels,errorLabel,stamp,bytes } from '../monitor'
const data=ref<MonitorStatus|null>(null),busy=ref(false),error=ref(''),notice=ref(''),testing=ref('')
const activeOnly=ref(true)
let timer:ReturnType<typeof setInterval>|undefined,disposed=false
const stale=computed(()=>!data.value?.last_check||Date.now()/1000-data.value.last_check>180)
const incidents=computed(()=>data.value?.incidents.filter(x=>!activeOnly.value||x.state==='active')||[])
function state(s:string){return stateLabels[s]||s}
async function load(){
  if(busy.value||disposed)return
  busy.value=true
  try{const value=await api<MonitorStatus>('/monitor');if(!disposed){data.value=value;error.value=''}}
  catch(e){if(!disposed){data.value=null;error.value=errorLabel(e instanceof Error?e.message:'无法读取监控状态')}}
  finally{busy.value=false}
}
async function test(channel:string){
  if(testing.value)return
  testing.value=channel;error.value='';notice.value=''
  try{
    await api('/monitor/test/'+encodeURIComponent(channel),{})
    if(!disposed){notice.value='测试消息已入队，请查看下方通知记录。平台受理不等于手机已收到。';await load()}
  }catch(e){if(!disposed)error.value=errorLabel(e instanceof Error?e.message:'启动测试失败')}
  finally{testing.value=''}
}
onMounted(()=>{void load();timer=setInterval(()=>void load(),15000)})
onBeforeUnmount(()=>{disposed=true;if(timer!==undefined)clearInterval(timer)})
</script>
<template>
  <MonitorSettings @saved="load"/>
  <n-card title="系统健康" class="panel">
    <template #header-extra><n-button size="small" :loading="busy" @click="load">刷新状态</n-button></template>
    <n-alert v-if="error" type="error" :show-icon="false">{{error}}</n-alert>
    <n-alert v-if="notice" type="info" :show-icon="false">{{notice}}</n-alert>
    <template v-if="data">
      <n-alert v-if="data.config_error" type="error">监控配置无效：{{data.config_error}}</n-alert>
      <n-alert v-else-if="!data.enabled" type="info" :show-icon="false">本地监控未启用，可在上方开启并保存。</n-alert>
      <n-alert v-else-if="data.last_error||stale" type="warning" :show-icon="false">监控尚无近期成功检查或检查失败，请核查服务。不能据此认为系统健康。</n-alert>
      <div class="monitor-grid">
        <div><span>SQLite 读取</span><strong>{{data.database==='readable'?'可读':'未知'}}</strong><small>非全库完整性扫描</small></div>
        <div><span>当前异常</span><strong>{{data.active_count}}</strong><small>{{data.enabled&&!stale&&!data.last_error?'最近检查结果':'历史记录，状态待确认'}}</small></div>
        <div><span>磁盘已用</span><strong>{{data.disk?.used_pct==null?'—':data.disk.used_pct+'%'}}</strong><small>阈值 {{data.disk_used_threshold_pct}}%</small></div>
        <div><span>磁盘可用</span><strong>{{bytes(data.disk?.free_bytes)}}</strong><small>最低阈值 {{data.min_free_mib}} MiB</small></div>
        <div><span>最近日报交易日</span><strong>{{data.latest_report_date||'—'}}</strong><small>已归档记录，不代表数据完整</small></div>
        <div><span>最近检查（北京时间）</span><strong class="stamp">{{stamp(data.last_check)}}</strong><small>日报截止 {{data.report_deadline}}</small></div>
      </div>
      <p class="muted small">仅检查本地 SQLite、日报截止与日历、最近一次已记录的 MCP 投递、WebDAV 备份记录及数据库所在磁盘。正常时不发送成功通知；应用或服务器完全宕机时须依赖外部监控。</p>
    </template><div v-else-if="busy" class="empty">正在读取状态…</div>
  </n-card>
  <template v-if="data">
    <n-card title="通知渠道" class="panel">
      <p class="muted">通过上方网页配置通道；密钥和接收者 ID 不回显。支持同时开启两个通道。</p>
      <div class="channel-grid"><article v-for="(channel,key) in data.channels" :key="key"><div class="monitor-row"><strong>{{channelLabels[key]||key}}</strong><n-tag size="small" :type="channel.state==='configured'?'success':channel.state==='invalid'?'error':'default'">{{state(channel.state)}}</n-tag></div><p class="muted small">今日请求次数 {{channel.attempts_today}} / {{channel.daily_limit}}（包含失败及测试）</p><n-button size="small" :disabled="channel.state!=='configured'||!!testing||channel.attempts_today>=channel.daily_limit||!data.enabled" :loading="testing===key" @click="test(key)">发送测试通知</n-button></article></div>
      <p class="muted small">新异常合并通知；持续异常不重复推送。临时传输失败最多尝试三次，间隔至少15分钟。平台明确拒绝时停止；消息超过24小时不再发送。恢复状态仅在本地更新。</p>
    </n-card>
    <n-card title="异常记录" class="panel">
      <template #header-extra><label class="check"><input type="checkbox" v-model="activeOnly">仅未恢复</label></template>
      <div v-if="incidents.length" class="table-scroll capped"><table><thead><tr><th>异常</th><th>首次检测</th><th>最近检测</th><th>状态</th><th>结束时间</th></tr></thead><tbody><tr v-for="r in incidents" :key="r.id"><td>{{r.message}}</td><td>{{stamp(r.first_seen)}}</td><td>{{stamp(r.last_seen)}}</td><td><n-tag size="small" :type="r.state==='active'?'warning':r.state==='resolved'?'success':'default'">{{state(r.state)}}</n-tag></td><td>{{stamp(r.finished_at)}}</td></tr></tbody></table></div><div v-else class="empty">{{activeOnly?'暂无显示的未恢复异常':'暂无异常历史'}}</div>
      <p class="muted small">最多显示最近100条，未恢复记录优先。日报/日历异常监控窗口为7个自然日，超过窗口为过期，不代表问题已解决。</p>
    </n-card>
    <n-card title="通知投递记录" class="panel">
      <div v-if="data.notifications.length" class="table-scroll capped"><table><thead><tr><th>入队时间</th><th>通道</th><th>类型</th><th>状态</th><th>尝试</th><th>错误 / 下次重试</th></tr></thead><tbody><tr v-for="r in data.notifications" :key="r.id"><td>{{stamp(r.created_at)}}</td><td>{{channelLabels[r.channel]||r.channel}}</td><td>{{r.kind==='test'?'手动测试':'异常摘要'}}</td><td><n-tag size="small" :type="r.status==='accepted'?'success':r.status==='failed'?'error':'default'">{{state(r.status)}}</n-tag></td><td>{{r.attempts}}</td><td>{{r.last_error?errorLabel(r.last_error):'—'}}<div v-if="r.status==='pending'" class="muted small">不早于 {{stamp(r.next_attempt)}}</div></td></tr></tbody></table></div><div v-else class="empty">暂无通知记录</div>
      <p class="muted small">最近50条。平台已受理只表示 API 成功响应，不证明手机或微信已经接收。网络中断后重试可能造成有限的重复通知。</p>
    </n-card>
  </template>
</template>
<style scoped>
.monitor-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:12px 0}.monitor-grid>div,.channel-grid article{background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:12px;min-width:0}.monitor-grid span,.monitor-grid small{display:block;color:var(--muted);font-size:12px}.monitor-grid strong{display:block;font-size:22px;margin:6px 0;overflow-wrap:anywhere}.monitor-grid .stamp{font-size:16px}.channel-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.monitor-row{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}.check{display:flex;align-items:center;gap:5px;font-size:12px}.capped{max-height:480px}@media(max-width:700px){.monitor-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.monitor-grid strong{font-size:17px}.channel-grid{grid-template-columns:1fr}}
</style>
