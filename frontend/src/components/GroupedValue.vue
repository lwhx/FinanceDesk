<script setup lang="ts">
import type { FieldGroup } from '../archiveFields'
import { rawFieldUnit } from '../financeFormat'
import { conflictValue } from '../archiveJson'
import ArchiveValue from './ArchiveValue.vue'

defineProps<{ row: Record<string,unknown>; group?: FieldGroup }>()
</script>

<template>
  <span v-if="!group">—</span>
  <div v-else-if="group.conflict || group.incomplete" class="field-conflict">
    <strong>{{ group.conflict ? '字段冲突' : '同义字段缺值 · 仅展示' }}</strong>
    <div v-for="field in group.fields" :key="field">
      <code>{{ field }}</code>
      <span v-if="row[field] == null || String(row[field]).trim() === ''">—</span>
      <span v-else>{{ conflictValue(row[field]) }} {{ rawFieldUnit(row,field) }}</span>
    </div>
  </div>
  <ArchiveValue v-else :field="group.fields[0]" :value="row[group.fields[0]]" :row="row"/>
</template>

<style scoped>
.field-conflict{border-left:3px solid #d99532;padding-left:9px;overflow-wrap:anywhere;white-space:normal}
.field-conflict code{display:block;font-size:12px;color:var(--muted)}
</style>
