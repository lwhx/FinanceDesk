<script setup lang="ts">
import { computed,ref,onMounted,onBeforeUnmount } from 'vue'
import { NButton,NCard,NTag } from 'naive-ui'
import { api,ApiError } from '../api'
import { diagnosis,shortCommit,type Build,type Runtime } from '../deployment'

const props=defineProps<{web:Build;server:Runtime|null;checking:boolean}>()
const emit=defineEmits<{refresh:[]}>()
const message=computed(()=>diagnosis(props.web,props.server))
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
    <p class="small muted">仅核对当前实例，不查询远端最新版本。如果网页和服务都停留在旧版，请检查运行容器的镜像标签和域名指向。</p>
    <div class="checks"><slot/></div>
  </n-card>
</template>
<style scoped>
.build-grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(100%,172px),1fr))}
.build-grid>div{border-radius:8px;padding:12px;background:var(--bg)}
.build-grid strong{font-size:17px;margin-right:10px}
code{color:var(--accent)}
.checks{display:flex;gap:8px;flex-wrap:wrap}
</style>
