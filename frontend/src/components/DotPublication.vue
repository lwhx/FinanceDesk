<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NButton } from 'naive-ui'
import { sessions, type MarketSession } from '../marketSessions'
import { api } from '../api'
import type { PublicationData } from '../publications'
import { dotPrompt, reviewTaskRules, checkReceipt, checkArchive } from '../dotPublication'
import example from '../dotExample.json?raw'

const session = ref<MarketSession>('post_market')
const sample = ref(false)
const notice = ref('')
const oldRules=ref('')
const taskReview=computed(()=>reviewTaskRules(oldRules.value,session.value))
watch(sample,()=>{oldRules.value=''})
const area = ref<HTMLTextAreaElement>()
const text = computed(()=>sample.value?example:dotPrompt(session.value))
const day=ref(''),receipt=ref(''),result=ref(''),busy=ref(false)
let seq=0
watch([day,session,receipt,sample],()=>{result.value='';seq++},{flush:'sync'})
async function verify(){
  if(busy.value)return
  const checked=checkReceipt(receipt.value,day.value,session.value)
  if(!checked.version){result.value=checked.error??'未取得有效回执';return}
  const id=++seq
  busy.value=true
  result.value=''
  try{
    const data=await api<PublicationData>('/publications?days=1&end_date='+encodeURIComponent(day.value))
    if(id===seq)result.value=checkArchive(data.rows,day.value,session.value,checked.version)
  }catch{if(id===seq)result.value='未能读取正式记录，请稍后重试。'}
  finally{busy.value=false}
}
async function copy() {
  const value=text.value
  try {
    await navigator.clipboard.writeText(value)
    if(value===text.value)notice.value='已复制。'
  } catch {
    area.value?.select()
    notice.value='请手动复制选中的内容。'
  }
}
</script>
<template>
  <details class="dot">
    <summary>Dot 自动发布模板与完整测试示例</summary>
    <p class="muted small">v1.1.19 · 先检查当前连接是否支持预检、测试标记及三时段。旧接口仅可继续聊天交付，请勿降级试投。复制后在已授权的 Dot 任务中使用。模板要求先预检并开启严格模式，开盘分析与盘后复盘要求指数和板块可用率至少 1%，盘后还要求收盘价至少 1%。本页不会配置或执行外部任务。</p>
    <div class="table-tools">
      <label>模板时段 <select v-model="session" :disabled="sample" class="archive-date" @change="notice=''">
        <option v-for="s in sessions" :key="s.id" :value="s.id">{{s.title}}</option>
      </select></label>
      <label><input type="checkbox" v-model="sample" @change="notice=''">查看盘后测试 JSON</label>
      <n-button size="small" @click="copy">{{sample?'复制测试示例':'复制 Dot 模板'}}</n-button>
      <span role="status">{{notice}}</span>
    </div>
    <p v-if="sample">示例含虚构数据，只供测试预检。请保留 dry_run=true 和 is_test=true，切勿用作正式报告。</p>
    <textarea ref="area" rows="8" readonly :value="text" :aria-label="sample?'盘后测试示例':'Dot 模板'"></textarea>
    <details v-if="!sample">
      <summary>旧任务规则检查与迁移指引</summary>
      <p>选择任务原有时段，仅粘贴脱敏后的 FinanceDesk 归档指令。内容只在本页内存比较，不上传、不保存。请勿输入凭据、持仓或报告正文。</p>
      <textarea v-model="oldRules" aria-label="旧任务脱敏投递规则" rows="4" maxlength="32768" autocomplete="off" spellcheck="false"/>
      <n-button size="small" :disabled="!oldRules" @click="oldRules=''">清空规则</n-button>
      <div v-if="taskReview" role="status">
        <strong>{{taskReview.state==='same'?'模板匹配':taskReview.state==='chat'?'先核对交付方式':'待人工核对'}}</strong>
        <ul><li v-for="note in taskReview.notes" :key="note">{{note}}</li></ul>
      </div>
      <ol v-if="taskReview?.state!=='chat'&&taskReview?.state!=='redact'">
        <li>仅聊天任务保持原样。对已获授权的归档任务，先备份旧规则，保留执行时间、数据范围和聊天交付方式。</li>
        <li>在「系统管理 → MCP 服务」按同一授权核对权限及目录。刷新客户端工具，缺少参数时暂停归档。</li>
        <li>复制所选时段模板，只替换外部任务中的旧归档段落。删除旧版回退和跳过预检条款，避免两套规则同时执行。</li>
        <li>先严格预检。等下一次正常投递后核对回执、入库和质量。不要额外试投或补发历史稿。</li>
      </ol>
      <p class="muted small">只检查常见文字和参数。升级本站不会修改外部任务。</p>
    </details>
    <details v-if="!sample">
      <summary>用精简回执核对正式入库</summary>
      <p>选择上方模板时段，填写目标交易日和回执中的 success、status、dry_run、is_test、trade_date、report_type、version 七个字段。只在本页解析，仅读取目标日的站内归档状态。请勿粘贴令牌或报告原文。</p>
      <label>目标交易日 <input type="date" v-model="day"></label>
      <textarea aria-label="精简回执 JSON" v-model="receipt" maxlength="2048" rows="3" autocomplete="off" spellcheck="false"/>
      <div class="table-tools">
        <n-button size="small" :loading="busy" :disabled="!day||!receipt.trim()" @click="verify">核对正式记录</n-button>
        <n-button size="small" @click="receipt=''">清空回执</n-button>
      </div>
      <p role="status">{{result}}</p>
    </details>
  </details>
</template>
<style scoped>
.dot{margin:12px 0}
summary{cursor:pointer;color:var(--accent)}
textarea{display:block;box-sizing:border-box;width:100%;margin-top:10px;padding:10px;background:var(--bg);color:inherit;border:1px solid var(--border);border-radius:6px;resize:vertical;line-height:1.6}
</style>
