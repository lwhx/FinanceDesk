<script setup lang="ts">
import {computed, onMounted, ref} from 'vue'
import {NButton,NInput,NAlert} from 'naive-ui'
import {api,apiPut} from '../api'
import {scopeLabel,scopeDiff} from '../mcpScopes'
import {stamp} from '../time'
import McpScopePicker from './McpScopePicker.vue'

type State={name:string;status:string;expires_at?:string|null}
type Snapshot=State & {scopes:string}
type Event={at:string;before:Snapshot|null;after:Snapshot}
const props=defineProps<{token:State & {id:number;scopes:string[];revision:string}; timezone:string; errors:Record<string,string>}>()
const emit=defineEmits<{close:[];saved:[]}>()
const old=props.token
const endpoint='/settings/mcp/tokens/'+old.id
const name=ref(old.name), scopes=ref([...old.scopes]), paused=ref(old.status==='paused')
const password=ref(''), busy=ref(false), error=ref(''), history=ref<Event[]>()
const mode=ref('keep'), custom=ref(''), anchor=ref(Date.now())
const deadline=computed(()=>{
  if(mode.value==='keep')return old.expires_at??null
  if(mode.value==='never')return null
  if(mode.value==='custom')return custom.value?custom.value+':00+08:00':''
  return new Date(anchor.value+Number(mode.value)*86400000).toISOString()
})
const diff=computed(()=>scopeDiff(old.scopes,scopes.value))
const status=computed(()=>paused.value?'paused':'active')
const changed=computed(()=>name.value.trim()!==old.name || status.value!==old.status || deadline.value!==(old.expires_at??null)
  || diff.value.added.length>0 || diff.value.removed.length>0)
function end(value?:string|null){return value===null?'永不过期':stamp(value,props.timezone)}
function label(value:string){return value==='active'?'启用':value==='paused'?'暂停':'吊销'}
function describe(s:Snapshot){return [s.name,label(s.status),s.scopes.split(' ').map(scopeLabel).join('、'),end(s.expires_at)].join(' · ')}
async function save(){
  if(busy.value||!changed.value)return
  busy.value=true
  error.value=''
  try{
    await apiPut(endpoint,{revision:old.revision,name:name.value.trim(),scopes:scopes.value,
      status:status.value,expires_at:deadline.value,current_password:password.value})
    emit('saved')
  }catch(e){error.value=(e instanceof Error && props.errors[e.message])||'保存失败，请刷新后重试。'}
  finally{busy.value=false;password.value=''}
}
onMounted(async()=>{try{history.value=await api<Event[]>(endpoint+'/history')}catch{error.value='变更记录加载失败。'}})
</script>
<template>
  <section class="editor">
    <div class="table-tools"><strong>管理令牌 #{{old.id}} · {{old.name}}</strong><n-button size="small" :disabled="busy" @click="emit('close')">关闭</n-button></div>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <form v-if="old.status!=='revoked'" @submit.prevent="save">
      <n-input v-model:value="name" :maxlength="100" placeholder="令牌名称"/>
      <McpScopePicker v-model="scopes"/>
      <div class="table-tools">
        <label>有效期 <select v-model="mode" @change="anchor=Date.now()">
          <option value="keep">保持原到期时间</option>
          <option v-for="d in [30,90,180,365]" :key="d" :value="String(d)">从现在起 {{d}} 天</option>
          <option value="custom">指定到期时间</option><option value="never">永不过期</option>
        </select></label>
        <label v-if="mode==='custom'">北京时间 <input v-model="custom" type="datetime-local" required/></label>
        <label><input type="checkbox" v-model="paused"> 暂停使用（可恢复）</label>
      </div>
      <p>变更预览 · {{old.name}} → {{name.trim()}} · {{label(old.status)}} → {{label(status)}} · {{end(old.expires_at)}} → {{end(deadline)}}</p>
      <p>新增 {{diff.added.map(scopeLabel).join('、')||'无'}} · 移除 {{diff.removed.map(scopeLabel).join('、')||'无'}}</p>
      <n-alert v-if="diff.added.length||deadline===null||old.status==='paused'&&!paused" type="warning">所有持有此密钥的客户端都将受到影响。请确认密钥仍受信任。若有泄露风险，请吊销并更换密钥。</n-alert>
      <div class="table-tools"><n-input style="max-width:320px" v-model:value="password" type="password" :input-props="{autocomplete:'current-password'}" placeholder="管理员当前密码"/>
        <n-button type="primary" attr-type="submit" :loading="busy" :disabled="busy||!changed||!password||!name.trim()||!scopes.length||deadline===''">确认保存，保留原密钥</n-button>
      </div>
    </form>
    <details :open="old.status==='revoked'"><summary>管理记录 · 最近 50 次</summary>
      <p v-if="!history?.length">暂无记录，升级前的操作不会补记。</p>
      <p v-for="entry in history" :key="entry.at">{{stamp(entry.at,timezone)}} · {{entry.before?describe(entry.before):'新建'}} → {{describe(entry.after)}}</p>
    </details>
  </section>
</template>
<style scoped>
.editor{margin:12px 0;padding:14px;border:1px solid var(--border);border-radius:8px;overflow-wrap:anywhere}
select,input{padding:6px;background:var(--bg);color:inherit;border:1px solid var(--border);border-radius:5px}
summary{cursor:pointer}
</style>
