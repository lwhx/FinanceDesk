<script setup lang="ts">
import type { FieldGroup } from '../archiveFields'
import ArchiveValue from './ArchiveValue.vue'

defineProps<{ row: Record<string,unknown>; group?: FieldGroup }>()
</script>

<template>
  <span v-if="!group">—</span>
  <div v-else-if="group.conflict" class="field-conflict">
    <strong>字段冲突</strong>
    <div v-for="field in group.fields" :key="field">
      <code>{{ field }}</code>
      <span>{{ row[field] ?? '—' }} {{ row[field + '_unit'] ?? row.unit ?? '' }}</span>
    </div>
  </div>
  <ArchiveValue v-else :field="group.fields[0]" :value="row[group.fields[0]]" :row="row"/>
</template>

<style scoped>
.field-conflict{border-left:3px solid #d99532;padding-left:9px;overflow-wrap:anywhere;white-space:normal}
.field-conflict code{display:block;font-size:12px;color:var(--muted)}
</style>
