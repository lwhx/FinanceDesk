<script setup lang="ts">
import { computed, ref } from 'vue'
import { NButton } from 'naive-ui'
import { sessions, type MarketSession } from '../marketSessions'
import { dotPrompt } from '../dotPublication'
import example from '../dotExample.json?raw'

const session = ref<MarketSession>('post_market')
const sample = ref(false)
const notice = ref('')
const area = ref<HTMLTextAreaElement>()
const text = computed(()=>sample.value?example:dotPrompt(session.value))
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
    <p class="muted small">v1.1.13 · 先检查当前连接是否支持预检、测试标记及三时段。旧接口仅可继续聊天交付，请勿降级试投。复制后在已授权的 Dot 任务中使用。模板要求先预检并开启严格模式，开盘分析与盘后复盘要求指数和板块可用率至少 1%，盘后还要求收盘价至少 1%。本页不会配置或执行外部任务。</p>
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
  </details>
</template>
<style scoped>
.dot{margin:12px 0}
summary{cursor:pointer;color:var(--accent)}
textarea{display:block;box-sizing:border-box;width:100%;margin-top:10px;padding:10px;background:var(--bg);color:inherit;border:1px solid var(--border);border-radius:6px;resize:vertical;line-height:1.6}
</style>
