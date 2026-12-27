<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { NButton, NInput } from 'naive-ui'
import { api, apiPut } from '../api'

const url='/settings/mcp/publish-guard'
const enabled=ref<boolean>(), password=ref(''), busy=ref(false), message=ref('')
async function refresh(){
  try { enabled.value=(await api<{enabled:boolean}>(url)).enabled }
  catch { enabled.value=undefined }
}
async function toggle(){
  if(enabled.value===undefined||busy.value||!password.value)return
  busy.value=true
  try {
    enabled.value=(await apiPut<{enabled:boolean}>(url,{
      enabled:!enabled.value,expected:enabled.value,current_password:password.value
    })).enabled
    message.value='保护设置已更新'
  } catch {
    message.value='操作未确认，请检查管理员密码及最新状态。'
    await refresh()
  } finally { password.value='';busy.value=false }
}
onMounted(refresh)
</script>
<template>
  <h3>MCP 正式投递保护 · {{enabled===undefined?'读取未完成':enabled?'已开启':'兼容模式'}}</h3>
  <p>开启后会拦截旧版正式投递以及逐行证据不完整的正式稿。请先升级客户端与独立桥接服务并预检。须显式传入时段、正式标记、预检开关、严格模式及五项阈值。完整率和核实率须大于零，盘中和盘后另要求指数、板块阈值大于零，盘后还要求收盘价阈值大于零。正式稿的严格预检也会复核行级证据。测试稿和手工归档不受此开关影响。</p>
  <n-button v-if="enabled===undefined" @click="refresh">重新读取</n-button>
  <template v-else>
    <n-input v-model:value="password" type="password" placeholder="管理员当前密码" :disabled="busy" style="max-width:260px" />
    <n-button :disabled="busy||!password" @click="toggle">{{enabled?'关闭保护':'开启保护'}}</n-button>
  </template>
  <p role="status">{{message}}</p>
</template>
