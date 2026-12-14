<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { NCard, NButton, NTag, NAlert } from 'naive-ui'
import { api } from '../api'

interface Run {
  id:number; backup_day:string; trigger:string; started_at:number; finished_at:number|null
  status:string; filename:string|null; size_bytes:number|null; sha256:string|null
  error_code:string|null; warning_code:string|null
}
interface Status {
  enabled:boolean; configured:boolean; config_error:string|null; schedule:string|null
  timezone:string; keep:number|null; queued:boolean; running:boolean; runs:Run[]
}
const status=ref<Status|null>(null), error=ref(''), busy=ref(false), queued=ref(false)
let timer:ReturnType<typeof setInterval>|undefined
let disposed=false, loading=false
const names:Record<string,string>={success:'已验证',failed:'失败',running:'进行中'}
async function refresh(){
  if(loading||disposed)return
  loading=true
  try{const data=await api<Status>('/backups');if(!disposed){status.value=data;error.value='';queued.value=false}}
  catch(e){if(!disposed)error.value=e instanceof Error?e.message:'无法获取备份状态'}
  finally{loading=false}
}
async function run(){
  if(busy.value)return
  busy.value=true;error.value=''
  try{await api('/backups/run',{});queued.value=true;await refresh()}
  catch(e){error.value=e instanceof Error?e.message:'启动失败'}
  finally{busy.value=false}
}
function stamp(s:number|null){return s?new Date(s*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—'}
function size(n:number|null){if(n===null)return '—';return n>=1048576?(n/1048576).toFixed(2)+' MiB':(n/1024).toFixed(1)+' KiB'}
onMounted(()=>{void refresh();timer=setInterval(()=>{if(status.value?.configured||queued.value)void refresh()},10000)})
onBeforeUnmount(()=>{disposed=true;if(timer!==undefined)clearInterval(timer)})
</script>
<template>
  <n-card title="WebDAV 自动备份" class="panel">
    <template #header-extra><n-tag size="small" :type="status?.configured?'success':'default'">{{status?.configured?'已启用':status?.enabled?'配置异常':'未启用'}}</n-tag></template>
    <n-alert v-if="error" type="error" :show-icon="false">{{error}}</n-alert>
    <p v-if="status?.config_error" class="muted">配置错误：{{status.config_error}}。请检查服务器环境变量，不会显示账号密码或密钥。</p>
    <p v-if="status&&!status.enabled" class="muted">在服务器 .env 中设置 WEBDAV_BACKUP_ENABLED=1、HTTPS 地址、账号密码及独立加密密钥，重建 app 容器后启用。</p>
    <div class="backup-details" v-if="status?.configured">
      <div><span>自动执行</span><strong>每日 {{status.schedule}}（北京时间）</strong></div>
      <div><span>远端保留</span><strong>{{status.keep?('最近 '+status.keep+' 份已验证备份'):'不自动删除'}}</strong></div>
      <div><span>加密与校验</span><strong>AES-256-GCM / SHA-256</strong></div>
      <div><span>任务状态</span><strong>{{status.running?'正在备份':status.queued||queued?'排队中':'空闲'}}</strong></div>
    </div>
    <div class="table-tools"><div class="muted small">每日自动执行，失败间隔 15 分钟重试，最多 3 次。不会读取财经 MCP。</div><div class="backup-actions"><n-button size="small" @click="refresh">刷新</n-button><n-button size="small" type="primary" :loading="busy" :disabled="!status?.configured||status.running||status.queued||queued" @click="run">立即备份</n-button></div></div>
    <div v-if="status?.runs.length" class="table-scroll"><table><thead><tr><th>开始时间</th><th>方式</th><th>结果</th><th>文件 / 详情</th><th>大小</th></tr></thead><tbody><tr v-for="item in status.runs" :key="item.id"><td>{{stamp(item.started_at)}}</td><td>{{item.trigger==='scheduled'?'自动':'手动'}}</td><td><n-tag size="small" :type="item.status==='success'?'success':item.status==='failed'?'error':'default'">{{names[item.status]||item.status}}</n-tag></td><td><div class="backup-filename">{{item.filename||'—'}}</div><div v-if="item.error_code" class="muted small">{{item.error_code}}</div><div v-if="item.warning_code" class="muted small">保留策略警告：{{item.warning_code}}</div><details v-if="item.sha256"><summary>SHA-256</summary><pre>{{item.sha256}}</pre></details></td><td>{{size(item.size_bytes)}}</td></tr></tbody></table></div>
    <div v-else class="empty">暂无备份记录</div>
    <p class="muted small">远端只保存密文。请离线保存加密密钥；恢复先生成独立校验文件，不直接覆盖正在运行的数据库。配置与恢复命令见 docs/WEBDAV_BACKUP.md。</p>
  </n-card>
</template>
<style scoped>
.backup-details{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:12px 0 16px}.backup-details>div{background:var(--bg);border:1px solid var(--border);border-radius:7px;padding:12px}.backup-details span{display:block;color:var(--muted);font-size:12px;margin-bottom:5px}.backup-details strong{font-size:13px}.backup-actions{display:flex;gap:7px}.backup-filename{font-family:monospace;font-size:12px;overflow-wrap:anywhere}@media(max-width:600px){.backup-details{grid-template-columns:1fr}}
</style>
