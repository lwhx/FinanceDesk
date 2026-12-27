<script setup lang="ts">
import {sessionGoals} from '../dotPublication'
import {sessions} from '../marketSessions'
import type { PublicationTargets } from '../api'
const options = [
  ['min_completeness','最低完整度'], ['min_verified','最低核实率'],
  ['min_indices','指数最低可用率'], ['min_sectors','板块最低可用率'], ['min_closes','收盘价最低可用率'],
] as const
const model = defineModel<PublicationTargets>({required:true})
defineProps<{busy:boolean;locked?:boolean}>()
const emit = defineEmits<{changed:[]}>()
function update(key:keyof PublicationTargets, event:Event) {
  const input=event.target as HTMLInputElement
  const value=input.valueAsNumber
  model.value={...model.value,[key]:value}
  emit('changed')
}
</script>
<template>
  <details :open="Object.values(model).some(value=>value!==0)">
    <summary>{{locked?'本次修订质量目标（沿用时段最低要求）':'本次投递质量目标（可选）'}}</summary>
    <div v-if="!locked" class="table-tools">
      <button v-for="s in sessions" :key="s.id" type="button" :disabled="busy" @click="model=sessionGoals(s.id);emit('changed')">{{s.title}}最低目标</button>
    </div>
    <div class="table-tools">
      <label v-for="[key,label] in options" :key="key">{{label}}
        <input type="number" min="0" max="100" step="1" required :disabled="busy||locked"
          :value="model[key]" @input="update(key,$event)"> %
      </label>
    </div>
    <p v-if="!locked" class="muted small">填写 0 至 100 的整数，0 表示不限制。按适用模块计算，内容非空计入完整度，普通模式按核实声明计数。严格模式剔除占位正文和无内容的已核实模块。低于目标将阻止入库。修改后需重新预检。</p>
    <p class="muted small">指数、板块逐行计算，收盘价按证券去重。目标大于 0 时，空数据和不适用项目均无法通过。盘前和开盘分析请将收盘价目标设为 0。实际达标判断使用原始条数。</p>
  </details>
</template>
<style scoped>
details{margin:8px 0}summary{cursor:pointer}input{padding:4px;width:5em;color:inherit;background:var(--bg);border:1px solid var(--border);border-radius:4px}
</style>
