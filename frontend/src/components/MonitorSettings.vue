<script setup lang="ts">
import {ref,onMounted} from 'vue'
import {NCard,NButton,NInput,NInputNumber,NSwitch,NCheckbox,NAlert} from 'naive-ui'
import {api} from '../api'
interface Config {revision:number;enabled:boolean;notify:boolean;deadline:string;disk_used_pct:number;min_free_mib:number;daily_limit:number;events:string[];available_events:string[];config_error:string|null;serverchan_key_configured:boolean;telegram_token_configured:boolean;telegram_chat_configured:boolean;provider_states:Record<string,string>}
const emit=defineEmits<{saved:[]}>()
const config=ref<Config|null>(null),busy=ref(false),error=ref(''),notice=ref('')
const serverchan=ref(''),telegram=ref(''),chat=ref(''),editServerchan=ref(false),editTelegram=ref(false),editChat=ref(false)
const labels:Record<string,string>={calendar_missing:'交易日历缺失',report_missing:'日报缺失',mcp_publish:'MCP 投递失败',disk_space:'磁盘空间不足',disk_probe:'磁盘检测失败',backup_config:'备份配置异常',backup_failed:'备份失败',backup_overdue:'备份逾期',backup_retention:'备份保留策略异常'}
const messages:Record<string,string>={monitor_busy:'监控正在检查或发送，请稍后重新保存',settings_conflict:'配置已变更，请重新读取',invalid_monitor_config:'监控时间、阈值或事件设置无效',invalid_notification_channel:'通知凭据格式无效，请同时检查 Telegram Token 和 Chat ID',notification_channel_required:'启用通知前至少配置一个有效通道'}
function fail(e:unknown){const code=e instanceof Error?e.message:'操作失败';error.value=messages[code]||code}
function clearSecrets(){serverchan.value='';telegram.value='';chat.value='';editServerchan.value=false;editTelegram.value=false;editChat.value=false}
async function load(){
  busy.value=true;error.value='';notice.value=''
  try{config.value=await api<Config>('/settings/monitor');clearSecrets()}
  catch(e){fail(e)}finally{busy.value=false}
}
function toggleEvent(event:string,checked:boolean){
  if(!config.value)return
  const events=new Set(config.value.events)
  if(checked)events.add(event);else events.delete(event)
  config.value.events=[...events]
}
async function save(){
  if(!config.value||busy.value)return
  busy.value=true;error.value='';notice.value=''
  try{
    const c=config.value
    config.value=await api<Config>('/settings/monitor',{revision:c.revision,enabled:c.enabled,notify:c.notify,deadline:c.deadline,disk_used_pct:c.disk_used_pct,min_free_mib:c.min_free_mib,daily_limit:c.daily_limit,events:c.events,serverchan_key:editServerchan.value?serverchan.value:null,telegram_token:editTelegram.value?telegram.value:null,telegram_chat:editChat.value?chat.value:null})
    clearSecrets();notice.value='设置已保存并生效，无需重启。';emit('saved')
  }catch(e){fail(e)}finally{busy.value=false}
}
onMounted(load)
</script>
<template>
  <n-card class="panel" title="监控与消息通知设置">
    <template #header-extra><n-button size="small" :disabled="busy" @click="load">重新读取</n-button></template>
    <n-alert v-if="error" type="error">{{error}}</n-alert>
    <n-alert v-if="notice" type="success">{{notice}}</n-alert>
    <form v-if="config" class="monitor-settings" @submit.prevent="save">
      <label class="toggle">启用系统监控<n-switch v-model:value="config.enabled"/></label>
      <label>日报投递截止时间（北京时间）<n-input v-model:value="config.deadline" placeholder="21:30"/></label>
      <label>磁盘使用率告警 (%)<n-input-number v-model:value="config.disk_used_pct" :min="50" :max="99"/></label>
      <label>最少可用磁盘空间 (MiB)<n-input-number v-model:value="config.min_free_mib" :min="0" :max="1000000"/></label>
      <label class="toggle">启用外部通知<n-switch v-model:value="config.notify"/></label>
      <label>每个通道每日请求上限<n-input-number v-model:value="config.daily_limit" :min="1" :max="100"/></label>
      <div class="provider">
        <strong>Server酱</strong>
        <label class="toggle">修改 SendKey（{{config.serverchan_key_configured?'已保存':'未配置'}}）<n-switch v-model:value="editServerchan"/></label>
        <label v-if="editServerchan">新 SendKey（留空清除）<n-input v-model:value="serverchan" type="password" autocomplete="off"/></label>
      </div>
      <div class="provider">
        <strong>Telegram</strong>
        <label class="toggle">修改 Bot Token（{{config.telegram_token_configured?'已保存':'未配置'}}）<n-switch v-model:value="editTelegram"/></label>
        <label v-if="editTelegram">新 Bot Token（留空清除）<n-input v-model:value="telegram" type="password" autocomplete="off"/></label>
        <label class="toggle">修改 Chat ID（{{config.telegram_chat_configured?'已保存':'未配置'}}）<n-switch v-model:value="editChat"/></label>
        <label v-if="editChat">新 Chat ID（留空清除）<n-input v-model:value="chat" autocomplete="off"/></label>
      </div>
      <strong>需要发送通知的事件</strong>
      <div class="events"><n-checkbox v-for="event in config.available_events" :key="event" :checked="config.events.includes(event)" @update:checked="toggleEvent(event,$event)">{{labels[event]||event}}</n-checkbox></div>
      <p class="muted small">未勾选的异常仍记录在系统健康页。更换接收者、停用通道或调整事件范围时，相关旧通知队列自动过期，避免错误发送；密钥不会回显。</p>
      <n-button attr-type="submit" type="primary" :loading="busy">保存设置</n-button>
    </form>
  </n-card>
</template>
<style scoped>
.monitor-settings{display:grid;gap:12px;max-width:620px;margin-top:12px}.monitor-settings label{display:grid;gap:6px}.monitor-settings .toggle{display:flex;justify-content:space-between;align-items:center;gap:10px}.provider{border:1px solid var(--border);border-radius:8px;padding:12px;display:grid;gap:10px}.events{display:flex;flex-wrap:wrap;gap:12px}
</style>
