<script setup lang="ts">
import { computed } from 'vue'
import { archiveGroups, type ArchiveCheck } from '../publications'
import { fieldLabel, qualityFieldLabel } from '../sections'
import { reasonLabels, rowRanges } from '../qualityHints'

const props = defineProps<{check:ArchiveCheck}>()
const groups = computed(()=>archiveGroups(props.check))
const isModule = (section:string)=>['market_funds','market_sentiment'].includes(section)
</script>

<template>
  <details v-if="groups.length" class="diagnostic">
    <summary>查看缺失字段与改进建议</summary>
    <p>以下行号从 1 开始，每组最多列出前 20 个。请打开上方对应版本，在日报质量中核对完整清单。</p>
    <section v-for="group in groups" :key="group.key">
      <strong>{{group.title}}</strong>
      <p v-if="group.guidance">{{group.guidance}}</p>
      <ul v-if="group.items.length">
        <li v-for="item in group.items" :key="[item.section,item.field,item.reason].join('.')">
          <b>{{fieldLabel(item.section)}} · {{qualityFieldLabel(item.field)}}</b>
          <code>{{item.field}}</code>
          <div>{{reasonLabels[item.reason] || '请核对来源和口径'}} · {{item.count}} 条</div>
          <div v-if="!isModule(item.section)">涉及第 {{rowRanges(item.indices)}} 行{{item.count>item.indices.length?' 等':''}}</div>
          <div v-if="item.missing_count">字段缺失 {{item.missing_count}} 条<template v-if="!isModule(item.section) && item.missing_indices?.length"> · 第 {{rowRanges(item.missing_indices)}} 行{{item.missing_count>item.missing_indices.length?' 等':''}}</template></div>
          <div class="muted">{{item.hint}}</div>
        </li>
      </ul>
    </section>
    <p>仅在取得真实依据后补全日期、来源和核实状态。未确认的记录保持原状态，不得通过改标或填零达标。</p>
  </details>
</template>

<style scoped>
.diagnostic{overflow-wrap:anywhere;line-height:1.65}
summary{cursor:pointer;color:var(--accent)}
code{display:block;white-space:normal}
ul{padding-left:16px;margin:6px 0 10px}
p,li{margin:6px 0}
section{border-top:1px solid var(--border);padding-top:6px}
</style>
