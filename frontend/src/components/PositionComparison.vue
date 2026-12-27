<script setup lang="ts">
import {ref,watch} from 'vue'
import {api} from '../api'
const props=defineProps<{day:string;version?:number|null}>()
type Comparison={version:number|null;snapshot:{as_of:string;version:number}|null
  available:{ledger:boolean;synced:boolean;report:boolean}
  report_state:'absent'|'calendar'|'unverified'|'available'
  rows:{symbol:string;ledger:number|null;synced:number|null;report:number|null;state:'different'|'matched'|'unknown'}[]}
const states={different:'有差异',matched:'可比项一致',unknown:'缺少对照'}
const reports={absent:'无对应日报',calendar:'开市状态未确认',unverified:'持仓未完整核实',available:'已核实'}
const info=ref<Comparison>(),failed=ref(false)
watch(()=>[props.day,props.version],async (_,__,cleanup)=>{
  let active=true
  cleanup(()=>{active=false})
  info.value=undefined;failed.value=false
  try{
    const data=await api<Comparison>('/portfolio/reconcile?as_of='+props.day+(props.version?'&report_version='+props.version:''))
    if(active)info.value=data
  }catch{if(active)failed.value=true}
},{immediate:true})
</script>
<template>
  <section v-if="info">
    <h3>同日持仓数量核对 · {{day}} · {{info.rows.filter(r=>r.state==='different').length}} 项差异</h3>
    <p>账本{{info.available.ledger?'已建立':'未建立'}} · 同步{{info.available.synced?'快照 V'+info.snapshot?.version:info.snapshot?'仅有较早快照 '+info.snapshot.as_of:'暂无记录'}} · 日报 {{info.version?'V'+info.version:''}} {{reports[info.report_state]}}</p>
    <p class="muted small">仅比较已知数量。破折号表示无法核对，零表示该来源已确认没有这笔持仓。核对不会覆盖任何记录。</p>
    <div class="table-scroll" v-if="info.rows.length"><table>
      <thead><tr><th>证券</th><th>账本</th><th>同步快照</th><th>日报</th><th>结果</th></tr></thead>
      <tbody><tr v-for="r in info.rows" :key="r.symbol"><td>{{r.symbol}}</td><td>{{r.ledger??'—'}}</td><td>{{r.synced??'—'}}</td><td>{{r.report??'—'}}</td><td>{{states[r.state]}}</td></tr></tbody>
    </table></div>
    <p v-else>没有可列出的非零持仓。</p>
  </section>
  <p v-else-if="failed" role="alert">无法读取持仓核对结果，请刷新。</p>
</template>
