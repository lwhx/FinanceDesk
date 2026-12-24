<script setup lang="ts">
const selected = defineModel<string[]>({required:true})
const options = [
  ['reports.write', '投递日报', '预检、归档和补更三个时段的日报'],
  ['reports.read', '查询日报', '报告正文、质量、归档状态、健康摘要和日历'],
  ['research.read', '查询研究', '个股研究、观察清单和观点验证'],
  ['trades.read', '查询交易', '有效交易的数量、价格和费用，不含备注'],
  ['portfolio.read', '读取持仓', '股票、数量、成本和快照版本'],
  ['market.read', '查询行情', '补充日线，配合查询研究可查看价格缺口'],
  ['market.sync', '补充行情', '写入核实的交易日历与未复权日线'],
  ['portfolio.sync', '同步持仓', '保存整份持仓快照，须先勾选读取持仓'],
]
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
