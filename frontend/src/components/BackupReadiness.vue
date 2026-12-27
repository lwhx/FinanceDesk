<script setup lang="ts">
import {computed,ref,onMounted} from 'vue'
import {stamp} from '../time'
import {api} from '../api'
import {backupStatus,type BackupState} from '../readiness'
defineProps<{migration?:boolean}>()
const data=ref<BackupState>(),busy=ref(false),failed=ref(false)
const state=computed(()=>backupStatus(data.value))
const drill=ref<{verified:boolean;modified:number;size:number;revision:string;versions:number}>()
const problem=ref('')
async function rehearse(){
  if(busy.value)return
  busy.value=true;drill.value=undefined;problem.value=''
  const tips:Record<string,string>={
    drill_space:'临时磁盘空间不足。',snapshot_missing:'暂无可演练快照。',drill_busy:'已有演练进行中。',
    snapshot_changed:'快照已变更，请重新核对。',snapshot_in_use:'存在日志或共享文件，请使用独立快照。',
    unsupported_backup_schema:'备份版本不受支持。',not_financedesk_database:'快照结构不符合 FinanceDesk 要求。'
  }
  try{drill.value=await api('/backups/local-drill',{})}
  catch(e){problem.value=(e instanceof Error&&tips[e.message])||'演练失败，请核对快照完整性、文件权限和临时空间。'}
  finally{await reload()}
}
async function refresh(){
  drill.value=undefined;problem.value=''
  await reload()
}
async function reload(){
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
    <p v-if="busy">正在核对备份，请稍候…</p>
    <p v-else-if="failed" role="alert">备份状态读取失败，无法判断是否可恢复。</p>
    <template v-else>
      <p>{{state.local}} · {{state.drill}}</p>
      <details v-if="data?.local_history?.length"><summary>本地演练历史 · 最近 {{data.local_history.length}} 次</summary>
        <div v-for="r in data.local_history" :key="r.at">{{stamp(r.at)}} · {{r.verified?'通过 · '+r.revision+' · '+r.versions+' 个报告版本':'失败 · '+r.code}}</div>
      </details>
      <p>{{state.offsite}}</p>
      <p>WebDAV · {{state.remote}} · 定时备份{{data?.scheduled?'已开启':'未开启'}} · {{state.restore}}</p>
      <p class="muted small">只统计 /backups 顶层非空 .sqlite、.sqlite3 和 .db 文件，文件存在不代表内容完整。恢复校验也不能替代异机恢复演练。</p>
      <button type="button" :disabled="!data?.local?.count" @click="rehearse">演练恢复最新本地快照</button>
      <small>仅在临时目录校验数据库结构、完整性、外键及恢复副本，不替换线上数据库，不执行任务。结束后清除副本。</small>
      <p v-if="drill?.verified" role="status">本地副本演练通过 · {{stamp(drill.modified)}} · {{drill.revision}} · {{drill.versions}} 个报告版本。尚需核对备份日期与异机启动能力。</p>
      <p v-if="problem" role="alert">{{problem}}</p>
      <p v-if="migration">{{state.ok?'请确认备份包含本次迁移的全部版本。':'尚未确认当前目标可恢复，建议先备份并校验，再迁移。'}}</p>
    </template>
  </section>
</template>
<style scoped>button{margin-left:10px;color:var(--accent);border:0;background:none}</style>
