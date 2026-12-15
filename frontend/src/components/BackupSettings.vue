<script setup lang="ts">
import {ref,onMounted} from 'vue'
import {NCard,NButton,NInput,NInputNumber,NSwitch,NAlert} from 'naive-ui'
import {api} from '../api'
interface Config {revision:number;enabled:boolean;configured:boolean;config_error:string|null;url:string;username:string;password_configured:boolean;key_configured:boolean;schedule:string;keep:number;timeout:number}
const emit=defineEmits<{saved:[]}>()
const config=ref<Config|null>(null),password=ref(''),replacePassword=ref(false),key=ref(''),current=ref(''),revealed=ref('')
const error=ref(''),notice=ref(''),busy=ref(false)
const errors:Record<string,string>={invalid_webdav_url:'请输入不含账号、密码或查询参数的 HTTPS 专用目录地址',invalid_webdav_config:'启用前请填写有效地址、账号和密码',invalid_backup_schedule:'请输入有效的北京时间 HH:mm',invalid_backup_key:'备份密钥格式无效',backup_key_rotation_not_supported:'现有备份密钥不能覆盖，请先离线保存并联系维护者迁移',backup_busy:'备份任务正在排队或执行，结束后再保存',settings_conflict:'配置已变更，请刷新后重新编辑',invalid_current_password:'当前管理员密码错误'}
function fail(e:unknown){const code=e instanceof Error?e.message:'操作失败';error.value=errors[code]||code}
async function load(){
  busy.value=true;error.value='';revealed.value='';current.value=''
  try{config.value=await api<Config>('/settings/webdav');password.value='';replacePassword.value=false;key.value=''}
  catch(e){fail(e)}finally{busy.value=false}
}
async function save(){
  if(!config.value||busy.value)return
  busy.value=true;error.value='';notice.value='';revealed.value=''
  try{
    const c=config.value
    config.value=await api<Config>('/settings/webdav',{revision:c.revision,enabled:c.enabled,url:c.url,username:c.username,password:replacePassword.value?password.value:null,key:key.value||null,schedule:c.schedule,keep:c.keep,timeout:c.timeout})
    password.value='';replacePassword.value=false;key.value='';notice.value='已保存，无需重启容器。请离线保存备份密钥。';emit('saved')
  }catch(e){fail(e)}finally{busy.value=false}
}
async function test(){
  busy.value=true;error.value='';notice.value=''
  try{const r=await api<{backup_count:number}>('/settings/webdav/test',{});notice.value='已保存配置连接成功，可读取 '+r.backup_count+' 份备份。请用立即备份验证写入和完整性。'}
  catch(e){fail(e)}finally{busy.value=false}
}
async function reveal(){
  busy.value=true;error.value='';revealed.value=''
  try{revealed.value=(await api<{key:string}>('/settings/webdav/key',{current_password:current.value})).key}
  catch(e){fail(e)}finally{busy.value=false;current.value=''}
}
onMounted(load)
</script>
<template>
  <n-card class="panel" title="WebDAV 备份设置">
    <template #header-extra><n-button size="small" :disabled="busy" @click="load">重新读取</n-button></template>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <n-alert v-if="notice" type="success">{{notice}}</n-alert>
    <template v-if="config">
      <form class="settings-form" @submit.prevent="save">
        <label class="toggle">自动备份 <n-switch v-model:value="config.enabled" /></label>
        <label>专用 HTTPS 目录<n-input v-model:value="config.url" placeholder="https://dav.example.com/backups/"/></label>
        <label>WebDAV 账号<n-input v-model:value="config.username" autocomplete="off"/></label>
        <label class="toggle">修改密码（{{config.password_configured?'已保存':'未设置'}}） <n-switch v-model:value="replacePassword"/></label>
        <label v-if="replacePassword">新密码（留空表示清除）<n-input v-model:value="password" type="password" autocomplete="new-password"/></label>
        <label v-if="!config.key_configured">现有备份密钥（迁移时填写，否则自动生成）<n-input v-model:value="key" type="password" autocomplete="off"/></label>
        <label>每天备份时间（北京时间）<n-input v-model:value="config.schedule" placeholder="03:00"/></label>
        <label>远端保留份数（0 不自动删除）<n-input-number v-model:value="config.keep" :min="0" :max="3650"/></label>
        <label>网络超时（秒）<n-input-number v-model:value="config.timeout" :min="5" :max="300"/></label>
        <div class="actions"><n-button type="primary" attr-type="submit" :loading="busy">保存设置</n-button><n-button :disabled="busy" @click="test">测试已保存连接</n-button></div>
      </form>
      <div v-if="config.key_configured" class="key-section">
        <p class="muted">备份加密密钥已保存。请单独离线保存密钥，否则无法跨服务器恢复。现有密钥不会随设置修改而轮换。</p>
        <div class="actions"><n-input v-model:value="current" type="password" placeholder="当前管理员密码" autocomplete="current-password"/><n-button :disabled="busy||!current" @click="reveal">查看备份密钥</n-button></div>
        <div v-if="revealed"><n-input :value="revealed" readonly/><n-button size="small" @click="revealed=''">隐藏密钥</n-button></div>
      </div>
    </template>
  </n-card>
</template>
<style scoped>
.settings-form{max-width:620px;display:grid;gap:12px;margin-top:12px}
.settings-form label{display:grid;gap:6px}.settings-form .toggle{display:flex;justify-content:space-between;align-items:center}
.actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.actions .n-input{max-width:340px}
.key-section{max-width:620px;margin-top:20px;border-top:1px solid var(--border);padding-top:12px}
</style>
