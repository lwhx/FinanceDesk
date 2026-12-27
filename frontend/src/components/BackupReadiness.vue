<script setup lang="ts">
import {computed,ref,onMounted} from 'vue'
import {api} from '../api'
import {backupStatus,type BackupState} from '../readiness'
defineProps<{migration?:boolean}>()
const data=ref<BackupState>(),busy=ref(false),failed=ref(false)
const state=computed(()=>backupStatus(data.value))
async function refresh(){
  busy.value=true;failed.value=false
  try{data.value=await api<BackupState>('/backups/readiness')}
  catch{failed.value=true;data.value=undefined}
  finally{busy.value=false}
}
onMounted(refresh)
defineExpose({refresh})
</script>
<template>
  <section>
    <strong>{{migration?'迁移前备份核对':'本地、WebDAV 与恢复能力'}}</strong>
    <button type="button" :disabled="busy" @click="refresh">重新核对</button>
    <p v-if="busy">正在读取备份状态…</p>
    <p v-else-if="failed" role="alert">备份状态读取失败，无法判断是否可恢复。</p>
    <template v-else>
      <p>{{state.local}} · {{state.remote}} · 定时备份{{data?.scheduled?'已开启':'未开启'}} · {{state.restore}}</p>
      <p class="muted small">只统计 /backups 顶层非空 .sqlite、.sqlite3 和 .db 文件，文件存在不代表内容完整。恢复校验也不能替代异机恢复演练。</p>
      <p v-if="migration">{{state.ok?'请确认备份包含本次迁移的全部版本。':'尚未确认当前目标可恢复，建议先备份并校验，再迁移。'}}</p>
    </template>
  </section>
</template>
<style scoped>button{margin-left:10px;color:var(--accent);border:0;background:none}</style>
