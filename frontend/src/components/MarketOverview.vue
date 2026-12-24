<script setup lang="ts">
import {computed,ref} from 'vue'
import {NCard,NButton} from 'naive-ui'
import type {Report} from '../api'
const props=defineProps<{report:Report}>()
const order=ref<'leaders'|'laggards'|'all'>('leaders')
function records(section:string){
  const rows=props.report[section],quality=props.report.data_quality[section]
  if(!Array.isArray(rows)||quality?.status!=='verified')return []
  return rows.flatMap((row,i)=>{
    const id=row?.name||row?.thscode||row?.code
    const raw=row?.pct_change
    if(typeof id!=='string'||(row.trade_date&&row.trade_date!==props.report.trade_date))return []
    if(typeof raw!=='number'&&!(typeof raw==='string'&&/^-?[0-9]+([.][0-9]+)?$/.test(raw)))return []
    const change=Number(raw)
    if(!Number.isFinite(change)||change < -100||change>10000)return []
    return [{name:id,change,id:id+'-'+i,label:(change>0?'+':'')+change.toFixed(2)+'%'}]
  })
}
const indices=computed(()=>records('market_indices').slice(0,8))
const sectors=computed(()=>records('sector_rankings').sort((a,b)=>b.change-a.change))
const up=computed(()=>sectors.value.filter(x=>x.change>0).length)
const down=computed(()=>sectors.value.filter(x=>x.change<0).length)
const shown=computed(()=>order.value==='all'?sectors.value:order.value==='leaders'
  ?sectors.value.filter(s=>s.change>0).slice(0,12)
  :sectors.value.filter(s=>s.change<0).slice(-12).reverse())
function shade(n:number){
  const light=41-Math.min(16,Math.abs(n)*3)
  return n===0?'#536577':'hsl('+(n>0?357:161)+' 57% '+light+'%)'
}
</script>
<template>
  <div v-if="indices.length" class="tape">
    <div v-for="i in indices" :key="i.id"><span>{{i.name}}</span><strong :class="i.change>0?'rise':i.change<0?'fall':''">{{i.label}}</strong></div>
  </div>
  <n-card v-if="sectors.length" class="panel" title="板块热力图">
    <div class="tools">
      <div class="caption"><span class="rise">涨 {{up}}</span> · 平 {{sectors.length-up-down}} · <span class="fall">跌 {{down}}</span></div>
      <div class="buttons">
        <n-button v-for="o in (['leaders','laggards','all'] as const)" :key="o" size="small" :type="order===o?'primary':'default'" @click="order=o">{{o==='leaders'?'领涨':o==='laggards'?'领跌':'全部'}}</n-button>
      </div>
    </div>
    <p v-if="!shown.length" class="empty">这份报告没有{{order==='leaders'?'上涨':'下跌'}}的板块。</p>
    <div v-else class="heat">
      <div v-for="sector in shown" :key="sector.id" :style="{backgroundColor:shade(sector.change)}">
        <span>{{sector.name}}</span><strong>{{sector.label}}</strong>
      </div>
    </div>
    <p class="muted small">仅统计这份报告中已核实且有涨跌幅的 {{sectors.length}} 个板块。颜色深浅代表涨跌幅绝对值，每格等面积。</p>
  </n-card>
</template>
<style scoped>
.tape{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(142px,100%),1fr));gap:10px;margin-top:12px}
.tape>div{display:grid;gap:3px;border-radius:10px;border:1px solid var(--border);padding:14px;background:var(--panel)}
.tape span,.heat span{overflow-wrap:anywhere;font-size:13px}
.tape strong{font-size:22px}.rise{color:#c54849}.fall{color:#168362}
.dark .rise{color:#ff8787}.dark .fall{color:#56cea1}
.heat{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(132px,100%),1fr));grid-auto-rows:1fr;gap:5px}
.heat>div{display:flex;flex-direction:column;gap:3px;color:#fff;padding:12px;border-radius:6px;justify-content:center}
.heat strong,.tape strong{font-variant-numeric:tabular-nums}.heat strong{font-size:17px}
.tools,.buttons{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.tools{justify-content:space-between;margin-bottom:12px}
@media(max-width:510px){.heat,.tape{grid-template-columns:repeat(2,minmax(0,1fr))}.tape>div{padding:10px}}
</style>
