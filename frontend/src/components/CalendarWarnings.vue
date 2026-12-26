<script setup lang="ts">
import { computed } from 'vue'
import { NAlert, NButton } from 'naive-ui'
import { calendarWarning, yearBoundaryWarning, type YearBoundary } from '../publications'

const props = defineProps<{ future?:string[]; boundary?:YearBoundary|null }>()
const emit = defineEmits<{calendar:[year:number]}>()
// The rolling window often overlaps January. List each missing date just once.
const dates = computed(()=>[...new Set([...(props.future??[]),...(props.boundary?.missing??[])])].sort())
const years = computed(()=>[...new Set(dates.value.map(day=>Number(day.slice(0,4))))])
</script>

<template>
  <n-alert v-if="dates.length" type="warning" class="coverage">
    <strong v-if="boundary?.missing.length">{{yearBoundaryWarning(boundary)}}</strong>
    <p v-if="future?.length">{{calendarWarning(future)}}</p>
    <details>
      <summary>查看缺少的日期（共 {{dates.length}} 天，重叠日期只计一次）</summary>
      <p>{{dates.join('、')}}</p>
    </details>
    <n-button v-for="year in years" :key="year" size="small" @click="emit('calendar',year)">前往日历维护 · {{year}} 年</n-button>
  </n-alert>
</template>

<style scoped>
.coverage{margin-bottom:10px;overflow-wrap:anywhere}
.coverage p,.coverage details{margin:6px 0}
.coverage summary{cursor:pointer}
.coverage button{margin:4px 8px 0 0}
</style>
