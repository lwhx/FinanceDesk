<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { NCard, NAlert, NButton } from 'naive-ui'
import { api } from '../api'
import { scopeLabel, type McpTool } from '../mcpScopes'
type Catalog={tools:McpTool[];version:string}
const emit=defineEmits<{catalog:[tools:McpTool[]]}>()
const props=defineProps<{tokens:{id:number;name:string;status:string;expired?:boolean;scopes:string[]}[]}>()
const catalog=ref<Catalog>(), selection=ref(0), busy=ref(false), failed=ref(false)
const active=computed(()=>props.tokens.filter(t=>t.status==='active'&&!t.expired))
const visible=computed(()=>{
  const allowed=active.value.find(t=>t.id===selection.value)?.scopes??[]
  return catalog.value?.tools.filter(t=>!selection.value||t.scopes.every(x=>allowed.includes(x)))??[]
})
const publish=computed(()=>visible.value.find(t=>t.name==='publish_daily_report'))
const ready=computed(()=>['dry_run','require_clean','min_completeness','min_verified'].every(p=>publish.value?.parameters.includes(p)))
async function load(){
  busy.value=true;failed.value=false
  try{catalog.value=await api('/settings/mcp/catalog')}
  catch{failed.value=true;catalog.value=undefined}
  finally{busy.value=false;emit('catalog',catalog.value?.tools??[])}
}
onMounted(load)
</script>
<template>
  <n-card title="MCP 工具与权限核对" class="panel">
    <div class="table-tools">
      <label>本机工具目录 <select v-model.number="selection">
        <option :value="0">全部注册工具</option>
        <option v-for="t in active" :key="t.id" :value="t.id">令牌 {{t.name}} · #{{t.id}}</option>
      </select></label>
      <span v-if="catalog">v{{catalog.version}} · 匹配 {{visible.length}} / {{catalog.tools.length}} 个</span>
      <n-button size="small" @click="load" :loading="busy">重读服务端目录</n-button>
    </div>
    <n-alert v-if="failed" type="error">无法读取服务端目录，请确认前后端版本一致。</n-alert>
    <template v-if="catalog">
      <p>全部注册工具显示本站目录总数。可在此筛选独立 Bearer 令牌，或<a href="#oauth-tools">核对各项 OAuth 实际授权</a>。</p>
      <p v-if="!publish">当前选择不含日报投递权限，请核对所选令牌。</p>
      <n-alert v-else-if="!ready" type="warning">服务端预检参数不完整，请先检查运行版本。</n-alert>
      <p v-else>投递接口支持 dry_run 与 require_clean。先用 dry_run=true 预检，查看质量提示。严格模式遇到警告或排除项将阻止归档。可选 min_completeness 和 min_verified 分别设置最低完整度、核实率（整数百分比，0 关闭），预检和提交时须带上相同参数。</p>
      <p class="muted">此处只检查本站已注册工具与权限，无法读取客户端缓存。若客户端缺少参数，请刷新工具列表。若缺少工具，请对照实际授权范围，调整 OAuth 权限后需重新授权。</p>
      <details><summary>查看工具、必要权限及参数</summary>
        <div class="table-scroll"><table><thead><tr><th>工具</th><th>需要全部权限</th><th>顶层参数</th></tr></thead>
        <tbody><tr v-for="t in visible" :key="t.name"><td>{{t.name}}</td>
          <td>{{t.scopes.map(s=>scopeLabel(s)+' ('+s+')').join('、')}}</td>
          <td>{{t.parameters.join('、')||'无'}}</td></tr></tbody></table></div>
      </details>
    </template>
  </n-card>
</template>
<style scoped>
label,select{max-width:100%}select{background:var(--bg);color:inherit;padding:5px;border:1px solid var(--border);border-radius:5px}
summary{cursor:pointer}p{overflow-wrap:anywhere}td{max-width:340px;white-space:normal;overflow-wrap:anywhere}
</style>
