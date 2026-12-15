<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { NCard,NInput,NButton,NAlert } from 'naive-ui'
import { api,ApiError } from '../api'
const emit=defineEmits<{changed:[]}>()
const username=ref(''),origin=ref(''),timezone=ref('Asia/Shanghai')
const current=ref(''),password=ref(''),confirm=ref('')
const loading=ref(true),saving=ref(false),error=ref('')
async function load(){
  loading.value=true;error.value=''
  try{
    const result=await api<{username:string;timezone:string;web_origin:string}>('/settings/account')
    username.value=result.username;origin.value=result.web_origin;timezone.value=result.timezone
  }catch(e){error.value=e instanceof Error?e.message:'读取失败'}
  finally{loading.value=false}
}
async function save(){
  error.value=''
  if(password.value.length<10||password.value!==confirm.value){error.value='新密码至少10字符，两次密码须一致';return}
  if(!current.value){error.value='请输入当前密码';return}
  saving.value=true
  try{
    await api('/settings/account',{username:username.value,current_password:current.value,new_password:password.value})
    emit('changed')
  }catch(e){error.value=e instanceof ApiError&&e.detail==='invalid_current_password'?'当前密码错误':e instanceof Error?e.message:'保存失败'}
  finally{saving.value=false;current.value='';password.value='';confirm.value=''}
}
onMounted(load)
</script>
<template>
  <n-card class="panel" title="管理员与基础设置">
    <p class="muted">管理员账号存储在加密配置中心。修改账号或密码会注销所有现有会话。</p>
    <dl class="facts"><dt>访问地址</dt><dd>{{origin||'读取中'}}</dd><dt>业务时区</dt><dd>{{timezone}}</dd></dl>
    <form class="account-settings-form" @submit.prevent="save">
      <label>管理员账号<n-input v-model:value="username" :disabled="loading" autocomplete="username"/></label>
      <label>当前密码<n-input v-model:value="current" type="password" autocomplete="current-password"/></label>
      <label>新密码<n-input v-model:value="password" type="password" autocomplete="new-password"/></label>
      <label>确认新密码<n-input v-model:value="confirm" type="password" autocomplete="new-password"/></label>
      <n-alert v-if="error" type="error">{{error}}</n-alert>
      <n-button type="primary" attr-type="submit" :loading="saving" :disabled="loading||!origin">保存并重新登录</n-button>
    </form>
  </n-card>
</template>
<style scoped>
.account-settings-form{max-width:520px;display:flex;flex-direction:column;gap:12px}
.account-settings-form label{display:grid;gap:6px}
</style>
