<script setup lang="ts">
import {windowDays} from '../publicationWindow'
defineProps<{disabled?:boolean}>()
</script>
<template>
  <label>发布统计范围
    <select v-model.number="windowDays" :disabled="disabled">
      <option v-for="days in [7,14,30]" :key="days" :value="days">{{days}} 天</option>
    </select>
  </label>
</template>
