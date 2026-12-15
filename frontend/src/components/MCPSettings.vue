<script setup lang="ts">
import {ref,onMounted} from 'vue'
import {NCard,NButton,NInput,NInputNumber,NSwitch,NAlert,NTag,NPopconfirm} from 'naive-ui'
import {api} from '../api'
interface Config {revision:number;enabled:boolean;public_url:string;legacy_bridge_enabled:boolean;allowed_hosts:string[];oauth_supported:boolean}
interface Token {id:string;name:string;kind:string;created_at:number;expires_at:number|null;revoked_at:number|null;last_used_at:number|null}
const cfg=ref<Config|null>(null),tokens=ref<Token[]>([]),busy=ref(false),error=ref(''),notice=ref('')
const name=ref('Dot 日报投递'),days=ref<number|null>(90),unlimited=ref(false),password=ref(''),revealed=ref(''),testToken=ref('')
const labels:Record<string,string>={invalid_mcp_url:'公网 MCP 必须使用 HTTPS，地址须以 /mcp 结尾',settings_conflict:'设置已变更，请重新读取',mcp_token_invalid_or_disabled:'Token 不有效或 MCP 尚未启用',invalid_current_password:'管理员密码错误',legacy_bridge_cannot_enable:'旧桥接入口一旦关闭不能在网页重新启用',mcp_token_limit:'最多同时保留50个有效 Token'}
function fail(e:unknown){const code=e instanceof Error?e.message:'操作失败';error.value=labels[code]||code}
async function load(){busy.value=true;error.value='';try{const [a,b]=await Promise.all([api<Config>('/settings/mcp'),api<Token[]>('/settings/mcp/tokens')]);cfg.value=a;tokens.value=b}catch(e){fail(e)}finally{busy.value=false}}
async function save(){if(!cfg.value)return;busy.value=true;error.value='';notice.value='';try{const c=cfg.value;cfg.value=await api<Config>('/settings/mcp',{revision:c.revision,enabled:c.enabled,public_url:c.public_url,legacy_bridge_enabled:c.legacy_bridge_enabled});notice.value='MCP 配置已实时生效。'}catch(e){fail(e)}finally{busy.value=false}}
async function create(){busy.value=true;error.value='';notice.value='';revealed.value='';try{const r=await api<{token:string}>('/settings/mcp/tokens',{name:name.value,expires_in_days:unlimited.value?null:days.value,current_password:password.value});revealed.value=r.token;testToken.value=r.token;tokens.value=await api<Token[]>('/settings/mcp/tokens');notice.value='Token 已创建，仅本次显示，请安全保存。'}catch(e){fail(e)}finally{password.value='';busy.value=false}}
async function revoke(id:string){busy.value=true;error.value='';try{await api('/settings/mcp/tokens/'+encodeURIComponent(id)+'/revoke',{});revealed.value='';testToken.value='';tokens.value=await api<Token[]>('/settings/mcp/tokens');cfg.value=await api<Config>('/settings/mcp');notice.value='Token 已吊销。'}catch(e){fail(e)}finally{busy.value=false}}
async function test(){busy.value=true;error.value='';try{await api('/settings/mcp/test',{token:testToken.value});notice.value='本地 Token 鉴权成功，外部网络和 ChatGPT 接入仍需验证。'}catch(e){fail(e)}finally{testToken.value='';busy.value=false}}
async function copy(value:string){try{await navigator.clipboard.writeText(value);notice.value='已复制'}catch{error.value='无法访问剪贴板，请手动复制'}}
function stamp(n:number|null){return n?new Date(n*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—'}
function state(t:Token){return t.revoked_at?'已吊销':t.expires_at&&t.expires_at<=Date.now()/1000?'已过期':'有效'}
onMounted(load)
</script>
<template>
  <n-card class="panel" title="MCP 服务管理">
    <template #header-extra><n-button size="small" @click="load" :disabled="busy">刷新</n-button></template>
    <n-alert v-if="error" type="error">{{error}}</n-alert><n-alert v-if="notice" type="success">{{notice}}</n-alert>
    <template v-if="cfg">
      <form class="mcp-form" @submit.prevent="save">
        <label class="toggle">启用日报投递 MCP<n-switch v-model:value="cfg.enabled"/></label>
        <label>外部 MCP 地址<n-input v-model:value="cfg.public_url" placeholder="https://mcp.example.com/mcp"/></label>
        <n-button size="small" @click="copy(cfg.public_url)">复制 MCP 地址</n-button>
        <label v-if="cfg.legacy_bridge_enabled" class="toggle">旧双容器兼容入口<n-switch v-model:value="cfg.legacy_bridge_enabled"/></label>
        <p v-if="cfg.legacy_bridge_enabled" class="muted small">迁移旧部署后请关闭此入口。旧内部密钥不属于新网页 Token。</p>
        <p class="muted small">MCP 只开放 publish_daily_report，静态 Bearer 鉴权独立于网页登录。公网域名仍须配置 HTTPS 反向代理。ChatGPT OAuth / Dot 无人值守兼容性尚未确认。</p>
        <n-button attr-type="submit" type="primary" :loading="busy">保存 MCP 设置</n-button>
      </form>
      <h3>创建访问 Token</h3>
      <form class="mcp-form" @submit.prevent="create">
        <label>名称<n-input v-model:value="name"/></label>
        <label class="toggle">长期有效<n-switch v-model:value="unlimited"/></label>
        <label v-if="!unlimited">有效期（天）<n-input-number v-model:value="days" :min="1" :max="3650"/></label>
        <label>当前管理员密码<n-input v-model:value="password" type="password" autocomplete="current-password"/></label>
        <n-button attr-type="submit" type="primary" :disabled="busy||!password||!name||(!unlimited&&!days)">创建 Token</n-button>
      </form>
      <div v-if="revealed" class="token-reveal"><n-alert type="warning">仅本次显示，离开页面后无法再次读取原 Token。</n-alert><n-input :value="revealed" readonly/><div class="mcp-actions"><n-button @click="copy(revealed)">复制 Token</n-button><n-button @click="revealed=''">隐藏</n-button></div></div>
      <h3>Token 管理</h3>
      <div class="table-scroll"><table><thead><tr><th>名称</th><th>状态</th><th>到期时间</th><th>最近使用</th><th>操作</th></tr></thead><tbody><tr v-for="t in tokens" :key="t.id"><td>{{t.name}}</td><td><n-tag size="small" :type="state(t)==='有效'?'success':'default'">{{state(t)}}</n-tag></td><td>{{t.expires_at?stamp(t.expires_at):'长期有效'}}</td><td>{{stamp(t.last_used_at)}}</td><td><n-popconfirm v-if="!t.revoked_at" @positive-click="revoke(t.id)"><template #trigger><n-button size="small" type="error" :disabled="busy">吊销</n-button></template>确认吊销？已发起的请求可能仍会完成。</n-popconfirm></td></tr></tbody></table></div>
      <div v-if="!tokens.length" class="empty">尚未创建 Token</div>
      <h3>验证 Token</h3><div class="mcp-actions"><n-input v-model:value="testToken" type="password" placeholder="输入待验证 Token" autocomplete="off"/><n-button :disabled="busy||!testToken" @click="test">本地鉴权测试</n-button></div>
    </template>
  </n-card>
</template>
<style scoped>
.mcp-form{display:grid;gap:12px;max-width:620px;margin:12px 0 20px}.mcp-form label{display:grid;gap:6px}.mcp-form .toggle{display:flex;justify-content:space-between;align-items:center}.mcp-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;max-width:620px}.mcp-actions .n-input{max-width:420px}.token-reveal{display:grid;gap:8px;max-width:620px;margin:12px 0}
</style>
