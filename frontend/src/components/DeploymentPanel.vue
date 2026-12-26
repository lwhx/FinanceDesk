<script setup lang="ts">
import { stamp } from '../time'
import { computed,ref,onMounted,onBeforeUnmount } from 'vue'
import { NButton,NCard,NTag,NAlert } from 'naive-ui'
import { api,ApiError } from '../api'
import { diagnosis,backupReminder,shortCommit,type Build,type Runtime } from '../deployment'

const props=defineProps<{web:Build;server:Runtime|null;checking:boolean;timezone:string}>()
const emit=defineEmits<{refresh:[]}>()
const message=computed(()=>diagnosis(props.web,props.server))
type Release = {current:string;latest:string|null;status:'current'|'ahead'|'update'|'unavailable';checked_at:number}
const release=ref<Release>()
const fetching=ref(false),lookupError=ref(false)
const backup=computed(()=>backupReminder(props.server?.backup))
const latestUrl='https://github.com/lwhx/FinanceDesk/releases/latest'
async function lookup(){
  if(fetching.value)return
  fetching.value=true
  lookupError.value=false
  release.value=undefined
  try{
    const info=await api<Release>('/runtime/release',{})
    if(!info?.latest || info.status==='unavailable')lookupError.value=true
    else release.value=info
  }catch{lookupError.value=true}
  finally{fetching.value=false}
}
const status=ref<string[]>([])
const busy=ref(false)
let alive=true

// Read a single day and at most one quality summary. A proxy serving index.html
// with a 200 must not be mistaken for a working data endpoint.
async function probe(){
  if(busy.value)return
  busy.value=true
  status.value=[]
  const results=await Promise.all([
    check('/publications?days=1','发布中心','rows'),
    check('/report-recheck?limit=1','历史复检','items'),
    check('/report-recheck/index?limit=1','批量复检目录','items')
  ])
  if(alive){status.value=results;busy.value=false}
}
async function check(path:string,label:string,key:string){
  try{
    const data=await api<Record<string,unknown>>(path)
    return label+(Array.isArray(data?.[key])?'可读取':'响应格式异常')
  } catch (e) {
    return label+'读取失败'+(e instanceof ApiError?'（HTTP '+e.status+'）':'')
  }
}
onMounted(probe)
onBeforeUnmount(()=>{alive=false})
</script>
<template>
  <n-card title="部署诊断" size="small" class="panel">
    <template #header-extra>
      <n-button size="small" :loading="busy||checking" @click="emit('refresh');probe()">重新核对</n-button>
    </template>
    <div class="build-grid">
      <div v-for="[name,build] in ([['当前网页',web],['后端服务',server],['容器内网页',server?.static]] as const)" :key="name">
        <div class="muted small">{{name}}</div>
        <strong>{{build?.version?'v'+build.version:'—'}}</strong>
        <code :title="build?.revision||''">{{shortCommit(build?.revision)}}</code>
      </div>
    </div>
    <p>{{checking?'正在核对版本…':message||'当前网页、服务与静态文件的版本和提交号一致。'}}</p>
    <div class="checks">
      <span v-if="busy">正在读取关键接口…</span>
      <n-tag v-for="s in status" :key="s" size="small" :type="s.endsWith('可读取')?'success':'warning'">{{s}}</n-tag>
    </div>
    <section class="upgrade">
      <div class="checks">
        <strong>正式版对比</strong>
        <n-button size="small" :loading="fetching" @click="lookup">检查 GitHub 更新</n-button>
        <a :href="latestUrl" target="_blank" rel="noopener noreferrer">查看最新发布 ↗</a>
      </div>
      <p class="small muted">点击检查时由服务端匿名查询本项目的 GitHub 正式版，成功结果缓存 15 分钟。不会自动拉取或重启容器。</p>
      <n-alert v-if="lookupError" type="warning">暂时无法确认最新版本。请稍后重试，或打开发布页手动核对。</n-alert>
      <n-alert v-if="release" :type="release.status==='update'||release.current!==server?.version?'warning':'info'">
        运行服务 v{{release.current}} · 最新正式版 {{release.latest}} · {{stamp(release.checked_at,timezone)}}（{{timezone}}）核对
        <p v-if="release.current!==server?.version">两次读取到的服务版本不同。请重新核对部署和反向代理。</p>
        <p v-else-if="release.status==='update'">有新版本。请先核对备份，再更新镜像并重建容器。可使用 <code>ghcr.io/lwhx/financedesk:{{release.latest}}</code></p>
        <p v-else-if="release.status==='ahead'">当前服务版本高于最新正式版，请确认部署分支。</p>
        <p v-else>服务版本号与最新正式版一致。前后端构建是否一致请参看上方诊断。</p>
      </n-alert>
      <details><summary>已拉取镜像，网页仍是旧版？</summary>
        <p>在原 Compose 目录执行以下只读命令。核对配置中的镜像和运行服务的版本、构建号。若容器已是新版而上方后端仍是旧版，请排查代理指向、其他实例和缓存。</p>
        <pre>docker compose config --images
docker compose ps
docker compose exec -T app python -m backend.deployment</pre>
      </details>
    </section>
    <p v-if="server?.backup" class="small">WebDAV 备份 · {{ backup || '自动备份已启用' }}。{{ server.backup.last_success ? '最近验证成功于 '+stamp(server.backup.last_success,timezone)+'（'+timezone+'）。' : '' }}升级前请确认可恢复的异机副本并保留原主密钥和挂载目录。</p>
    <div class="checks"><slot/></div>
  </n-card>
</template>
<style scoped>
.upgrade{margin-top:16px;padding:14px;background:var(--bg);border-radius:8px;overflow-wrap:anywhere}
summary{cursor:pointer;margin-top:10px}
pre{overflow:auto}
.build-grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(100%,172px),1fr))}
.build-grid>div{border-radius:8px;padding:12px;background:var(--bg)}
.build-grid strong{font-size:17px;margin-right:10px}
code{color:var(--accent)}
.checks{display:flex;gap:8px;flex-wrap:wrap}
</style>
