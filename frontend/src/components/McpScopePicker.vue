<script setup lang="ts">
import { mcpScopeOptions as options } from '../mcpScopes'

const selected = defineModel<string[]>({required:true})
function toggle(key:string) {
  const next = new Set(selected.value)
  if(next.has(key)){
    next.delete(key)
    if(key==='portfolio.read') next.delete('portfolio.sync')
  }else next.add(key)
  selected.value = [...next]
}
</script>

<template>
  <div class="scopes">
    <label v-for="[key,title,help] in options" :key="key" :class="{chosen:selected.includes(key)}">
      <input type="checkbox" :checked="selected.includes(key)" :value="key" @change="toggle(key)"
        :disabled="key==='portfolio.sync' && !selected.includes('portfolio.read')">
      <span><strong>{{title}}</strong> <code>{{key}}</code><small class="muted">{{help}}</small></span>
    </label>
  </div>
  <small v-if="!selected.length" class="muted">请至少选择一项权限。</small>
</template>

<style scoped>
.scopes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,270px),1fr));gap:8px;margin:8px 0 12px}
label{display:flex;gap:8px;align-items:flex-start;padding:10px;border:1px solid var(--border);border-radius:8px;cursor:pointer}
label.chosen{border-color:#42988c;background:rgba(66,152,140,.06)}
input{margin-top:5px;accent-color:#217e70}
code{font-size:12px;color:var(--muted);overflow-wrap:anywhere}
small{display:block;margin-top:3px}
</style>
