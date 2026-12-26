<script setup lang="ts">
import type { PublicationTargets } from '../api'
const model = defineModel<PublicationTargets>({required:true})
defineProps<{busy:boolean}>()
const emit = defineEmits<{changed:[]}>()
function update(key:keyof PublicationTargets, event:Event) {
  const input=event.target as HTMLInputElement
  const value=input.valueAsNumber
  model.value={...model.value,[key]:value}
  emit('changed')
}
</script>
<template>
  <details :open="!!(model.min_completeness || model.min_verified)">
    <summary>本次投递质量目标（可选）</summary>
    <div class="table-tools">
      <label>最低完整度 <input type="number" min="0" max="100" step="1" required :disabled="busy"
        :value="model.min_completeness" @input="update('min_completeness',$event)"> %</label>
      <label>最低核实率 <input type="number" min="0" max="100" step="1" required :disabled="busy"
        :value="model.min_verified" @input="update('min_verified',$event)"> %</label>
    </div>
    <p class="muted small">填写 0 至 100 的整数，0 表示不限制。按适用模块计算，内容非空计入完整度，全部核实的模块计入核实率。低于目标将阻止入库。修改后需重新预检。</p>
  </details>
</template>
<style scoped>
details{margin:8px 0}summary{cursor:pointer}input{padding:4px;width:5em;color:inherit;background:var(--bg);border:1px solid var(--border);border-radius:4px}
</style>
