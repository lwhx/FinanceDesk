import types from '../src/publicationTypes.json' with { type:'json' }
import { publicationFields } from '../src/mcpScopes.ts'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { acceptance } from '../src/acceptance.ts'
import { validTargets } from '../src/api.ts'

import tools from '../src/mcpContract.json' with { type:'json' }
import { labels } from '../src/sections.ts'
const web={version:'1.1.10',revision:'a'.repeat(40)}
const server={...web,static:web,acceptance:{schema_expected:'0018_oauth_access_scope',schema_current:true,active_by_kind:{},open_tasks:0}}
const ids=['pre_market','intraday','post_market']
const center={today:'2026-12-31',plans:Object.fromEntries(ids.map(id=>[id,{enabled:false,start_date:null}])),
  now:Date.parse('2026-12-31T00:00Z')/1000,timezone:'Asia/Shanghai',alert_channels:[],alert_sessions:[],future_missing:[],
  rows:Array.from({length:7},(_,i)=>ids.map(report_type=>({trade_date:'2026-12-'+(31-i),report_type,calendar:'open',state:'outside_plan',
    planned:'09:00',deadline:'09:15',monitor_enabled:false,in_plan:false,version:null,overdue:true}))).flat(),report_sessions:[]}
const catalog={...web,tools,publication_schema:{
  fields:publicationFields,types,
  report_types:['daily_market',...ids],test_flag:true,
}}
const review={items:[],more:false}

test('local acceptance separates operational reminders from endpoint success',()=>{
  const ok=acceptance(web,server,{center,catalog,review})
  assert.equal(ok.checks.length,5)
  assert.ok(ok.checks.every(c=>c.ok))
  assert.deepEqual(ok.todo,[])
  const d=acceptance(web,{...server,acceptance:{...server.acceptance,active_by_kind:{oauth_refresh:105},open_tasks:1}},
    {catalog,review,center:{...center,rows:[{...center.rows[0],in_plan:true},...center.rows.slice(1)],
      future_missing:['2027-01-01'],year_boundary:{missing:['2027-01-01','2027-01-02']}}})
  assert.match(d.todo.find(t=>t.action==='monitor').title,/105/)
  assert.match(d.todo.find(t=>t.action==='calendar').title,/2 天/)
  assert.equal(d.todo.find(t=>t.action==='calendar').year,2027)
  assert.match(d.todo.find(t=>t.action==='publications').title,/缺报 1 份/)
  assert.equal(d.todo.filter(t=>t.action==='governance').length,1)
})

test('missing responses, old MCP and unreadable latest cannot pass acceptance',()=>{
  assert.ok(acceptance(web,null,{}).checks.every(c=>!c.ok))
  const r=acceptance(web,server,{center:{...center,rows:[]},review:{items:[{quality:null}]},
    catalog:{...catalog,version:'1.1.5'}})
  assert.equal(r.checks.filter(c=>!c.ok).length,3)
})
test('publication percentages require integers within range',()=>{
  assert.ok(validTargets({min_verified:0,min_completeness:100}))
  for(const n of [NaN,-1,0.3,101,Infinity])assert.ok(!validTargets({min_verified:n,min_completeness:0}))
})

test('升级验收拒绝子集、重复工具、旧权限、旧参数和损坏响应',()=>{
  assert.equal(tools.length,20)
  for(const publication_schema of [undefined,{...catalog.publication_schema,test_flag:false},
    {...catalog.publication_schema,report_types:['daily_market']}]) {
    assert.equal(acceptance(web,server,{catalog:{...catalog,publication_schema},center,review}).checks[2].ok,false)
  }
  for(const changed of [
    tools.slice(0,4),tools.slice(0,-1),[...tools,tools[0]], [null],
    [{...tools[0],parameters:tools[0].parameters.slice(0,-1)},...tools.slice(1)],
    [{...tools[0],scopes:['reports.read']},...tools.slice(1)],
  ])assert.equal(acceptance(web,server,{catalog:{...catalog,tools:changed},center,review}).checks[2].ok,false)
  assert.equal(acceptance(web,{...server,acceptance:{schema_expected:'0017_market_tasks',schema_current:true}},
    {catalog,center,review}).checks[1].ok,false)
})

test('发布中心要求服务当天三个不同的时段，按服务时区跨日，异常置顶',()=>{
  const staleServer={...server,acceptance:{...server.acceptance,checked_at:center.now+86400}}
  assert.equal(acceptance(web,staleServer,{catalog,center,review}).checks[4].ok,false)
  const bad=center.rows.map(row=>({...row,trade_date:'2026-12-30'}))
  for(const override of [{rows:bad},{rows:[...center.rows,center.rows[2]]},{rows:[null]}, {alert_channels:{}},
    {today:'2026-12-30',rows:bad},{timezone:'invalid'},{now:center.now+86400},{plans:{}}]){
    const r=acceptance(web,{...server,acceptance:{...server.acceptance,open_tasks:2}},
      {catalog,center:{...center,...override},review})
    assert.equal(r.checks[4].ok,false)
    assert.ok(r.todo[0].urgent)
    assert.equal(r.todo[0].action,'publications')
  }
  assert.equal(acceptance(web,server,{catalog,review,center:{...center,now:center.now-3600}}).checks[4].ok,true)
})

test('复检核对模块计数、时段、可用行上限、日期与摘要，质量提醒不等于接口失败',()=>{
  const modules=Object.fromEntries(Object.keys(labels).filter(k=>k!=='data_sources').map(k=>[k,'verified']))
  const metric={usable:1,total:2}
  const statistics={market_indices:metric,sector_rankings:metric,closes:metric,turnover:true,net_inflow:false}
  const quality={session:'post_market',closing_archive:true,modules,counts:{verified:15},
    statistics,warnings:['closes.missing'],empty_modules:[]}
  const latest={trade_date:'2026-12-23',report_type:'post_market',version:2,quality}
  const check=review=>acceptance(web,server,{catalog,center,review}).checks[3].ok
  const valid=items=>check({items,more:true})
  assert.equal(valid([latest]),true)
  for (const warnings of [[],['market_summary.empty_module','market_summary.empty_module']]) {
    const items=[{...latest,quality:{...quality,empty_modules:['market_summary'],warnings}}]
    const result=acceptance(web,server,{catalog,center,review:{items,more:false}})
    assert.equal(result.checks[3].ok,true)
    assert.match(result.todo.find(t=>t.action==='governance' && !t.urgent).title,/1 项质量提示/)
  }
  assert.equal(valid([]),false)
  assert.equal(check({items:[]}),false)
  for(const row of [null,{...latest,quality:{}},{...latest,trade_date:'2026-02-30'},...[
    {modules:{}},{session:'intraday'},{counts:{verified:14}},{warnings:'ok'},{empty_modules:['x']},
    {statistics:{...statistics,closes:{usable:3,total:1}}}
  ].map(diff=>({...latest,quality:{...quality,...diff}}))])assert.equal(valid([row]),false)
})

test('升级验收通过时仍单独展示报告质量、缺报、后台状态和运行告警',()=>{
  const modules=Object.fromEntries(Object.keys(labels).filter(k=>k!=='data_sources').map(k=>[k,'verified']))
  const metric={usable:1,total:1}
  const statistics={market_indices:metric,sector_rankings:metric,closes:metric,turnover:true,net_inflow:true}
  const quality={session:'post_market',closing_archive:true,modules,counts:{verified:15},statistics,warnings:[],empty_modules:[]}
  const latest={trade_date:'2026-12-23',report_type:'post_market',version:2,quality}
  const check=(q,source,service=server)=>acceptance(web,service,{catalog,center:source,review:{items:[{...latest,quality:q}],more:false}}).health
  const idle={...center,worker_running:true}
  assert.deepEqual(check(quality,idle).map(h=>h.level),['ok','ok','neutral'])
  assert.deepEqual(acceptance(web,server,{catalog,center:idle,review}).health.map(h=>h.status),['基础检查通过','暂无正式报告','未启用计划'])
  const gaps={...idle,rows:[{...center.rows[0],in_plan:true},...center.rows.slice(1)]}
  const state=check({...quality,statistics:{...statistics,closes:{usable:0,total:2}},warnings:['closes.missing']},gaps)
  assert.deepEqual(state.map(h=>h.level),['ok','warn','error'])
  assert.match(state[1].note,/收盘价可用 0\/2/)
  assert.match(state[2].note,/超期缺报 1 份/)
  assert.equal(check({...quality,statistics:{...statistics,market_indices:{usable:0,total:0}}},idle)[1].level,'warn')
  assert.match(check(quality,{...idle,worker_running:false})[2].note,/后台服务未运行/)
  assert.match(check(quality,idle,{...server,acceptance:{...server.acceptance,active_by_kind:{report_missing:2}}})[2].note,/未恢复告警 2 项/)
  assert.deepEqual(check(null,undefined).map(h=>h.level),['error','neutral','neutral'])
})

test('近一周时段、历史日历、异常退回与过期投递分开诊断',()=>{
  const state=(patch={},rows=center.rows)=>{
    const data={...center,worker_running:true,rows:[{...rows[0],...patch},...rows.slice(1)]}
    return acceptance(web,server,{center:data,catalog,review})
  }
  for(const rows of [center.rows.slice(0,3),center.rows.slice(0,-1),[...center.rows.slice(0,-1),{...center.rows.at(-1),trade_date:'2026-12-01'}]]){
    const r=state({},rows)
    assert.equal(r.checks[4].ok,false)
    assert.match(r.health[2].note,/不完整/)
  }
  const unknown=state({},center.rows.map((r,i)=>i>=18?{...r,calendar:'unknown'}:r))
  assert.match(unknown.todo.find(t=>t.action==='calendar').title,/待补 1 天/)
  for(const [patch,word] of [[{schedule_failed:true},'预约失败'],[{state:'rejected',overdue:false},'退回'],
      [{version:1,delivery:{status:'expired',last_error:'queue_expired'}},'超时']]){
    const r=state(patch)
    assert.equal(r.health[2].level,'error')
    assert.ok(r.health[2].note.includes(word))
    assert.ok(r.todo.some(t=>t.title.includes(word)))
  }
  for(const reason of ['report_superseded','settings_changed','restored_queue']){
    assert.equal(state({version:1,schedule_failed:true,delivery:{status:'expired',last_error:reason}}).health[2].level,'neutral')
  }
})
