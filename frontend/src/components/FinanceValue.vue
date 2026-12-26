<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { formatFinance, type FinanceDisplay } from '../financeFormat'

const props = defineProps<{ item?: FinanceDisplay; field?: string; value?: unknown; row?: object; monochrome?: boolean }>()
const display = computed(() => props.item ?? formatFinance(props.field ?? '', props.value, props.row as Record<string, unknown> | undefined))
const original = ref(false)
watch([() => display.value?.raw, () => display.value?.text], () => { original.value = false })
</script>

<template>
  <button v-if="display && display.text !== display.raw" type="button" class="finance-value"
    :class="monochrome ? '' : display.tone" :aria-pressed="original"
    :aria-label="original ? '原值 ' + display.raw + '，恢复格式化显示' : display.text + '，查看原值'"
    :title="original ? '恢复格式化显示 ' + display.text : '原值 ' + display.raw + '，点击查看'"
    @click.stop="original = !original">{{ original ? display.raw : display.text }}</button>
  <data v-else-if="display" class="finance-value" :class="monochrome ? '' : display.tone" :value="display.raw">{{ display.text }}</data>
  <template v-else>{{ value ?? '—' }}</template>
</template>

<style scoped>
.finance-value{font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
td .finance-value{white-space:nowrap}
button.finance-value{color:inherit;background:none;border:0;padding:0;text-align:inherit;max-width:100%}
button.finance-value:is(:hover,:focus-visible,[aria-pressed=true]){text-decoration:underline dotted;text-underline-offset:3px}
.finance-value.up{color:#be333c}.finance-value.down{color:#087652}
.dark .finance-value.up{color:#ff9191}.dark .finance-value.down{color:#57d7ac}
</style>
