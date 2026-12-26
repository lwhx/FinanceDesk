<script setup lang="ts">
import { archiveJson } from '../archiveJson'
import { computed, ref, watch } from 'vue'
import { fieldLabel, fieldValue } from '../sections'
import { formatFinance } from '../financeFormat'
import { webUrl } from '../reportFields'
import FinanceValue from './FinanceValue.vue'

const props = defineProps<{ field: string; value: unknown; row?: Record<string, unknown>; depth?: number }>()
const amount = computed(() => formatFinance(props.field, props.value, props.row))
const link = computed(() => /^(?:url|link|href)$|_url$/.test(props.field) && webUrl(props.value))
const label = computed(() => fieldValue(props.field, props.value))
const open = ref(false)
watch(() => props.value, () => { open.value = false })
const nested = computed(() => Object.entries(props.value as object))
</script>

<template>
  <span v-if="value == null || value === ''">—</span>
  <a v-else-if="link" :href="link" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">查看原文 ↗</a>
  <FinanceValue v-else-if="amount" :item="amount"/>
  <span v-else-if="label" :title="String(value)">{{ label }}</span>
  <details v-else-if="typeof value === 'object'" :open="open" @toggle="open = ($event.target as HTMLDetailsElement).open">
    <summary>查看详情</summary>
    <template v-if="open">
      <pre v-if="(depth || 0) >= 4 || !nested.length">{{ archiveJson(value, 2) }}</pre>
      <dl v-else class="nested-record">
        <template v-for="[key,item] in nested" :key="key">
          <dt :title="key">{{ Array.isArray(value) ? '第 ' + (Number(key) + 1) + ' 项' : fieldLabel(key) }}</dt>
          <dd><ArchiveValue :field="key" :value="item" :depth="(depth || 0)+1"
            :row="Array.isArray(value) ? undefined : value as Record<string, unknown>"/></dd>
        </template>
      </dl>
    </template>
  </details>
  <span v-else>{{ typeof value === 'boolean' ? (value ? '是' : '否') : value }}</span>
</template>

<style scoped>
.nested-record{margin:6px 0 6px 6px;border-left:2px solid var(--border);padding-left:10px;white-space:normal}
.nested-record dt{font-size:12px;color:var(--muted)}
.nested-record dd{margin:0 0 6px;white-space:pre-wrap}
</style>
