<script setup lang="ts">
import FinanceValue from './FinanceValue.vue'
import {computed,ref} from 'vue'
import {NCard,NButton} from 'naive-ui'
import type {DailySeries} from '../marketSeries'
const props=defineProps<{indices:DailySeries;sectors:DailySeries}>()
const order=ref<'leaders'|'laggards'|'all'>('leaders')
const indices=computed(()=>props.indices.slice(0,8))
const sectors=computed(()=>[...props.sectors].sort((a,b)=>b.change-a.change))
const counted=computed(()=>sectors.value.filter(x=>!x.displayOnly))
const up=computed(()=>counted.value.filter(x=>x.change>0).length)
const down=computed(()=>counted.value.filter(x=>x.change<0).length)
const shown=computed(()=>order.value==='all'?sectors.value:order.value==='leaders'
  ?sectors.value.filter(s=>s.change>0).slice(0,12)
  :sectors.value.filter(s=>s.change<0).slice(-12).reverse())
function shade(n:number){
  const light=(n>0?41:29)-Math.min(14,Math.abs(n)*2.5)
  return n===0?'#536577':'hsl('+(n>0?357:161)+' 57% '+light+'%)'
}
</script>
<template>
  <div v-if="indices.length" class="tape">
    <div v-for="i in indices" :key="i.id"><span>{{i.name}}<small v-if="i.displayOnly"> · 仅展示</small></span><strong><FinanceValue field="pct_change" :value="i.change"/></strong></div>
  </div>
  <n-card v-if="sectors.length" class="panel" title="板块热力图">
    <div class="tools">
      <div class="caption" v-if="counted.length"><span :class="{rise:up>0}">涨 <FinanceValue field="up_count" :value="up"/></span> · 平 <FinanceValue field="flat_count" :value="counted.length-up-down"/> · <span :class="{fall:down>0}">跌 <FinanceValue field="down_count" :value="down"/></span></div>
      <div class="buttons">
        <n-button v-for="o in (['leaders','laggards','all'] as const)" :key="o" size="small" :type="order===o?'primary':'default'" @click="order=o">{{o==='leaders'?'领涨':o==='laggards'?'领跌':'全部'}}</n-button>
      </div>
    </div>
    <p v-if="!shown.length" class="empty">当前可展示的记录中没有{{order==='leaders'?'上涨':'下跌'}}的板块。</p>
    <div v-else class="heat">
      <div v-for="sector in shown" :key="sector.id" :style="{backgroundColor:shade(sector.change)}">
        <span>{{sector.name}}<small v-if="sector.displayOnly"> · 仅展示</small></span><strong><FinanceValue field="pct_change" :value="sector.change" monochrome/></strong>
      </div>
    </div>
    <p class="muted small">涨平跌统计覆盖 {{counted.length}} 个板块。<template v-if="counted.length!==sectors.length">仅展示的记录缺少稳定标识，不计入统计。</template>颜色深浅代表涨跌幅绝对值，每格等面积。</p>
  </n-card>
</template>
<style scoped>
.tape{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(142px,100%),1fr));gap:10px;margin-top:12px}
.tape>div{display:grid;gap:3px;border-radius:10px;border:1px solid var(--border);padding:14px;background:var(--panel)}
.tape span,.heat span{overflow-wrap:anywhere;font-size:13px}
.tape strong{font-size:22px}.rise{color:#be333c}.fall{color:#087652}
.dark .rise{color:#ff9191}.dark .fall{color:#57d7ac}
.heat{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(132px,100%),1fr));grid-auto-rows:1fr;gap:5px}
.heat>div{display:flex;flex-direction:column;gap:3px;color:#fff;padding:12px;border-radius:6px;justify-content:center}
.heat strong,.tape strong{font-variant-numeric:tabular-nums}.heat strong{font-size:17px}
.tools,.buttons{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.tools{justify-content:space-between;margin-bottom:12px}
@media(max-width:510px){.heat,.tape{grid-template-columns:repeat(2,minmax(0,1fr))}.tape>div{padding:10px}}
</style>
