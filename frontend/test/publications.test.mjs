import {test} from 'node:test'
import assert from 'node:assert/strict'
import {activeIncidentGroups,errorLabel} from '../src/monitor.ts'
import {archiveQuality,gapBreakdown,planChanges,slotLabel,sitePlan,wizardDraft,wizardChecks,linkPlans,publicationChecks,yearBoundaryWarning,planPreset,planPreview,deliveryAdvice,sessionSettings,calendarWarning,gapSummary,subscriptionWarning,groupDays,hasGap,slotDetail,retryBlockReason,retryRequest,failedBatches,canBackfill} from '../src/publications.ts'

const gap = {trade_date:'2026-12-25',report_type:'intraday',state:'missing',overdue:true,version:null,calendar:'open'}
const archive = {...gap,state:'archived',version:2,overdue:false,delivery:{id:31,status:'accepted',can_retry:false}}

test('only confirmed open, overdue, unarchived slots are gaps, including tests and rejected submissions',()=>{
  for (const state of ['rejected','test_only']) {
    assert.equal(hasGap({...gap,state}),true)
    assert.equal(slotDetail({...gap,state}),'超期缺报')
  }
  for (const row of [archive,{...gap,calendar:'unknown'},{...gap,calendar:'closed'},{...gap,overdue:false}])
    assert.equal(hasGap(row),false)
})

test('filter keeps the three sessions aligned on a day with gaps and skips archived days',()=>{
  const rows=[{...archive,report_type:'pre_market'},gap,{...archive,report_type:'post_market'},{...archive,trade_date:'2026-12-24'}]
  const days=groupDays(rows,true)
  assert.deepEqual(days.map(d=>d.day),['2026-12-25'])
  assert.deepEqual(days[0].slots.map(s=>s.report_type),['pre_market','intraday','post_market'])
  assert.equal(groupDays(rows,false).length,2)
})

test('an archived version survives later duplicate or rejected requests',()=>{
  assert.equal(slotDetail({...archive,submission:{status:'duplicate'}}),'平台已受理')
  assert.equal(slotDetail({...archive,submission:{status:'conflict'}}),'最近提交已退回')
  assert.equal(slotDetail({...archive,delivery:{status:'unknown'}}),'无推送记录')
})

test('retry request requires server permission, delivery id and exact archived version',()=>{
  assert.equal(retryRequest(archive),null)
  assert.equal(retryRequest({...archive,delivery:{can_retry:true}}),null)
  const delivery={id:17,status:'failed',can_retry:true}
  assert.equal(retryRequest({...gap,delivery}),null)
  assert.deepEqual(retryRequest({...archive,delivery}),{id:17,trade_date:'2026-12-25',report_type:'intraday',version:2})
})

test('history outside the plan remains backfillable but never increases planned gap totals',()=>{
  const old={...gap,state:'historical_gap',in_plan:false,overdue:false,historical_gap:true}
  assert.equal(hasGap(old),false)
  assert.equal(canBackfill(old),true)
  assert.equal(groupDays([old],true).length,0)
  assert.equal(slotDetail({...old,state:'test_only'}),'历史空档')
  for(const row of [old,gap]){
    assert.equal(canBackfill({...row,schedule:{status:'pending'}}),false)
    assert.equal(canBackfill({...row,schedule:{status:'running'}}),false)
    assert.equal(canBackfill({...row,migration_pending:true}),false)
  }
  assert.equal(canBackfill(gap),true)
  assert.equal(canBackfill(archive),false)
})

test('old failed batches remain visible after revision or acceptance without enabling replay',()=>{
  const row={...archive,delivery_history:[{version:2,status:'accepted'},{version:2,status:'failed'},{version:1,status:'failed'}]}
  assert.equal(failedBatches(row),2)
  assert.equal(retryRequest(row),null)
  assert.equal(failedBatches(gap),0)
})

test('订阅提示反映当前设置，不能推定历史投递状态',()=>{
  assert.match(subscriptionWarning('configured',[]),/未订阅/)
  assert.equal(subscriptionWarning('configured',['post_market']),'')
  assert.match(subscriptionWarning('disabled',['post_market']),/已关闭/)
  assert.match(subscriptionWarning('invalid',[]),/有效/)
  assert.equal(slotDetail({...archive,delivery:{status:'unknown'}}),'无推送记录')
})

test('按时段解释缺报，区分计划外监控与迁移阻塞',()=>{
  const rows=[gap,{...gap,report_type:'pre_market'},archive,
    {...gap,trade_date:'2026-12-23',report_type:'post_market',migration_pending:true},
    {...gap,trade_date:'2026-12-19',historical_gap:true,in_plan:false,monitor_enabled:true}]
  const summary=gapSummary(rows)
  assert.deepEqual(summary.bySession,{pre_market:1,intraday:1,post_market:1})
  assert.equal(summary.count,3)
  assert.equal(summary.days,2)
  assert.deepEqual(summary.migrationDays,['2026-12-23'])
  assert.deepEqual(summary.outsidePlan,['intraday'])
  assert.equal(canBackfill(rows[3]),false)
})

test('发布计划、推送订阅、缺报规则和异常渠道独立展示',()=>{
  const data={
    today:'2026-12-25',
    plans:{intraday:{enabled:true,start_date:'2026-12-26'}},
    rows:[{...gap,monitor_enabled:true,deadline:'10:15'}],
    report_sessions:[],report_updates:true,serverchan_state:'configured',
    alert_sessions:['intraday'],alert_channels:['serverchan','telegram'],monitor_enabled:true,
  }
  assert.deepEqual(sessionSettings(data,'intraday'),{
    scope:'2026-12-26 起',report:'未订阅',check:'已启用 · 10:15',alert:'Server酱、Telegram',
    outside:true,unsubscribed:false,
  })
  data.plans.intraday.start_date='2026-12-25'
  data.alert_sessions=[]
  const active=sessionSettings(data,'intraday')
  assert.ok(!active.outside && active.unsubscribed)
  assert.equal(active.alert,'仅站内记录')
  data.report_sessions=['intraday']
  data.serverchan_state='disabled'
  assert.equal(sessionSettings(data,'intraday').report,'已订阅，通道不可用')
  data.serverchan_state='configured'
  data.rows[0].monitor_enabled=false
  assert.equal(sessionSettings(data,'intraday').report,'已订阅，含修订')
  assert.equal(sessionSettings(data,'intraday').alert,'检查未启用')
})

test('日历预警包含首个未维护日期和实际天数',()=>{
  assert.equal(calendarWarning([]),'')
  assert.match(calendarWarning(['2026-12-30','2027-01-01']),/2 天交易日历.*2026-12-30/)
})

test('quick plan presets produce drafts, preserve inactive dates and support unrestricted history',()=>{
  const plans={
    pre_market:{enabled:true,start_date:'2026-12-20'},
    intraday:{enabled:true,start_date:null},
    post_market:{enabled:false,start_date:null},
  }
  const post=planPreset(plans,['post_market'],'2026-12-24')
  assert.deepEqual(post.post_market,{enabled:true,start_date:'2026-12-24'})
  assert.deepEqual(post.pre_market,{enabled:false,start_date:'2026-12-20'})
  assert.equal(post.intraday.enabled,false)
  assert.equal(plans.pre_market.enabled,true)
  assert.equal(plans.post_market.enabled,false)
  const all=planPreset(post,Object.keys(post),'')
  assert.ok(Object.values(all).every(rule=>rule.enabled && rule.start_date===null))
})

test('statistics preview includes previously excluded days and respects the start date',()=>{
  const plans={intraday:{enabled:true,start_date:'2026-12-25'},post_market:{enabled:false,start_date:null}}
  const rows=[gap,{...gap,trade_date:'2026-12-24'},archive,{...gap,calendar:'unknown'},
    {...gap,calendar:'closed'},{...gap,overdue:false},{...gap,overdue:false,historical_gap:true,in_plan:false,trade_date:'2026-12-26'},
    {...gap,report_type:'post_market'}]
  assert.deepEqual(planPreview(rows,plans),{previous:3,planned:2,historical:2})
})

test('delivery advice distinguishes absent history, disabled subscriptions and provider acceptance',()=>{
  assert.match(deliveryAdvice('unknown'),/无法判断/)
  assert.match(deliveryAdvice('unsubscribed'),/归档时未订阅/)
  assert.match(deliveryAdvice('accepted'),/核对收件/)
  assert.match(deliveryAdvice('failed'),/核对该版本能否补发/)
  assert.match(deliveryAdvice('pending'),/额度/)
})

test('三时段自检区分当前计划、历史记录、告警和推送配置',()=>{
  const ids=['pre_market','intraday','post_market']
  const data={
    today:'2026-12-25',
    plans:Object.fromEntries(ids.map(id=>[id,{enabled:true,start_date:null}])),
    rows:ids.map(report_type=>({...gap,trade_date:'2025-01-05',report_type,monitor_enabled:true,
      planned:'09:00',deadline:'09:15',in_plan:false})),
    report_sessions:ids,report_updates:true,serverchan_state:'configured',
    alert_sessions:ids,alert_channels:['serverchan'],monitor_enabled:true,worker_running:true,
    attempts_today:0,daily_limit:5,
  }
  assert.ok(publicationChecks(data).every(s=>s.planned && !s.issues.length))
  data.plans.pre_market.start_date='2026-12-26'
  data.report_sessions=['pre_market','post_market']
  data.rows[1].monitor_enabled=false
  data.rows[2].deadline='09:00'
  data.alert_sessions=['pre_market']
  const [pre,intraday,post]=publicationChecks(data)
  assert.deepEqual(pre.issues,['计划外仍在检查缺报','计划外仍订阅报告'])
  assert.deepEqual(intraday.issues,['计划内未订阅报告','未启用缺报检查'])
  assert.match(post.issues.join('，'),/截止时间.*仅站内/)
  data.alert_channels=[]
  data.attempts_today=5
  data.worker_running=false
  assert.match(publicationChecks(data)[0].issues.join('，'),/额度.*无可用通道.*后台服务/)
  assert.equal(data.plans.pre_market.enabled,true)
})

test('跨年提醒只列实际缺失日，完整或非窗口期不报警',()=>{
  assert.equal(yearBoundaryWarning(null),'')
  assert.equal(yearBoundaryWarning({year:2027,missing:[]}),'')
  assert.match(yearBoundaryWarning({year:2027,missing:['2027-01-03','2027-01-10']}),/2027.*2 天.*2027-01-03/)
})

test('告警分类使用全部未恢复统计，旧版接口只统计可见的未恢复记录',()=>{
  const incidents=[{state:'active',kind:'pre_market_missing'},{state:'resolved',kind:'calendar_missing'}]
  const groups=activeIncidentGroups({incidents,active_by_kind:{report_missing:105,mcp_publish:1,other:1,calendar_missing:2}})
  assert.deepEqual(groups.map(g=>[g.action,g.count]),[['publications',106],['calendar',2],['',1]])
  assert.deepEqual(activeIncidentGroups({incidents}).map(g=>[g.action,g.count]),[['publications',1]])
  assert.match(errorLabel('report_superseded'),/已受理.*旧版已停止重试/)
})

test('自检按北京时间换算到当日站点时间，跨日和夏令时分别处理',()=>{
  const day='2026-12-25'
  assert.equal(sitePlan(day,'09:00','America/Los_Angeles'),'2026-12-24 17:00')
  assert.equal(sitePlan('2026-06-25','09:00','America/Los_Angeles'),'2026-06-24 18:00')
  assert.equal(sitePlan(day,'20:30','Pacific/Auckland'),'2026-12-26 01:30')
  assert.equal(sitePlan(day,'20:30','Asia/Tokyo'),'2026-12-25 21:30')
  const ids=['pre_market','intraday','post_market']
  const data={
    timezone:'Asia/Tokyo',today:day,plans:Object.fromEntries(ids.map(id=>[id,{enabled:true,start_date:null}])),
    rows:ids.map(report_type=>({...gap,report_type,planned:'20:30',deadline:'21:00',monitor_enabled:true})),
    alert_channels:['serverchan'],alert_sessions:ids,report_sessions:ids,serverchan_state:'configured',
  }
  assert.match(publicationChecks(data)[2].issues.join('，'),/截止时间/)
  data.timezone='America/Los_Angeles'
  assert.deepEqual(publicationChecks(data)[2].issues,[])
  data.timezone='Pacific/Auckland'
  assert.match(publicationChecks(data)[2].issues.join('，'),/截止时间/)
})

test('向导允许独立修改各项，联动不可用的通道时保留原设置',()=>{
  const ids=['pre_market','intraday','post_market']
  const data={
    today:'2026-12-25',plans:Object.fromEntries(ids.map(id=>[id,{enabled:true,start_date:null}])),
    rows:ids.map(report_type=>({...gap,report_type,planned:'10:00',deadline:'10:30',monitor_enabled:true})),
    plans_revision:'initial',settings_revision:'existing',monitor_enabled:true,monitor_sessions:['post_market'],
    alert_channels:['serverchan'],alert_sessions:ids,report_sessions:ids,serverchan_state:'configured',
  }
  const draft=wizardDraft(data)
  draft.plans.pre_market.enabled=false
  const linked=linkPlans(draft,data)
  assert.equal(data.plans.pre_market.enabled,true)
  for (const key of ['monitor_sessions','alert_sessions','report_sessions'])
    assert.deepEqual(linked[key],['intraday','post_market'])
  linked.report_sessions.pop()
  assert.equal(linked.monitor_sessions.length,2)
  const archiveOnly=wizardChecks(linked,data)[2]
  assert.equal(archiveOnly.unsubscribed,true)
  assert.equal(archiveOnly.report,'未订阅')
  assert.deepEqual(archiveOnly.issues,[])
  assert.equal(data.report_sessions.length,3)
  const offline=linkPlans(draft,{...data,alert_channels:[],monitor_enabled:false,serverchan_state:'disabled'})
  assert.deepEqual(offline,draft)
})

test('failed delivery retries explain current blockers and reject stale controls',()=>{
  const delivery = {id:17,status:'failed',can_retry:true}
  for(const [reason,label] of Object.entries({
    worker_unavailable:'后台',disabled:'关闭通知',unsubscribed:'未订阅',updates_disabled:'修订版',no_key:'SendKey',
  })){
    assert.ok(retryBlockReason(reason).includes(label))
    assert.equal(retryRequest({...archive,delivery:{...delivery,retry_blocked:reason}}),null)
  }
  assert.equal(retryRequest({...archive,delivery:{...delivery,status:'pending'}}),null)
})

test('default plan uncertainty, disabled sessions and historical dates remain separate',()=>{
  const unconfirmed = {...gap,report_type:'pre_market',gap_kind:'unconfirmed'}
  const outside = {...gap,report_type:'post_market',overdue:false,in_plan:false,historical_gap:true,state:'historical_gap',gap_kind:'outside'}
  const earlier = {...outside,trade_date:'2026-12-24',report_type:'intraday',gap_kind:'historical'}
  const rows = [unconfirmed,gap,outside,earlier,{...archive,gap_kind:'missing'}]
  assert.deepEqual(gapBreakdown(rows),{missing:1,unconfirmed:1,outside:1,historical:1})
  assert.equal(slotLabel(unconfirmed),'计划待核对')
  assert.equal(slotLabel(outside),'计划外空档')
  assert.equal(slotDetail({...unconfirmed,state:'test_only'}),'计划待核对')
  assert.equal(slotLabel({...unconfirmed,state:'test_only'}),'仅测试')
  assert.equal(canBackfill(unconfirmed),true)
  assert.equal(groupDays(rows,'historical')[0].day,'2026-12-24')
  assert.deepEqual(groupDays(rows,'outside')[0].slots, [unconfirmed,gap,outside,rows[4]])
  assert.equal(groupDays([unconfirmed],'missing').length,0)
  assert.equal(groupDays([unconfirmed],'planned').length,1)
  assert.equal(groupDays([unconfirmed],'unconfirmed').length,1)
  const draft={pre_market:{enabled:false},intraday:{enabled:true,start_date:'2026-12-25'},post_market:{enabled:true}}
  assert.deepEqual(planChanges(rows,draft),{previous:1,unconfirmed:1,planned:2,outside:1,historical:1})
})

test('archive quality distinguishes template goals from incomplete modules and unreadable data',()=>{
  const none={total:0,usable:0,minimum:0,met:true}
  const check={met:true,empty:3,exclusions:0,warnings:0,rows:{market_indices:none,sector_rankings:none,closes:none}}
  assert.equal(archiveQuality(check),'模板门槛达标 · 3 个适用模块为空')
  assert.match(archiveQuality(null),/无法复核/)
  const rows={...check.rows,closes:{total:15,usable:0,minimum:1,met:false}}
  assert.match(archiveQuality({...check,rows,met:false,exclusions:5}),/未达模板门槛 · 收盘价 0\/15 未达标 · 5 组排除项/)
})

import {archiveGroups, plansDiffer, planScope} from '../src/publications.ts'

test('计划未动时保留待核对，主动选择全历史时才计入缺报',()=>{
  const slots=[gap,...Array.from({length:21},()=>({...gap,gap_kind:'unconfirmed'}))]
  const plans=Object.fromEntries(['pre_market','intraday','post_market'].map(k=>[k,{enabled:true,start_date:null}]))
  const draft=structuredClone(plans)
  draft.intraday.start_date=''
  assert.equal(plansDiffer(plans,draft),false)
  assert.match(planScope(draft.intraday,true),/推断/)
  assert.equal(planScope(draft.intraday,false),'全部日期')
  assert.deepEqual(planChanges(slots,draft,false),{previous:1,unconfirmed:21,planned:1,outside:0,historical:0})
  assert.equal(planChanges(slots,draft,true).planned,22)
  draft.intraday.enabled=false
  assert.ok(plansDiffer(plans,draft))
  assert.equal(planChanges(slots,draft,true).outside,22)
  draft.intraday.enabled=true
  draft.intraday.start_date='2026-12-26'
  assert.ok(plansDiffer(plans,draft))
  assert.equal(planChanges(slots,draft,true).historical,22)
})

test('发布复核按指标展示排除字段和零可用建议，区分无样本并保留其他诊断',()=>{
  const noData={met:false,minimum:1,total:0,usable:0}
  const zero={...noData,total:2}
  const details=['stock_daily','portfolio_snapshot','market_indices','market_funds'].map(section=>({section}))
  const rows={market_indices:zero,sector_rankings:noData,closes:zero}
  const groups=archiveGroups({rows,details,zero_usable:['market_indices','closes'],
    guidance:{market_indices:'核对来源',sector_rankings:'补齐后复检',closes:'核对持仓口径'}})
  assert.deepEqual(groups.map(g=>g.key),['market_indices','sector_rankings','closes','other'])
  assert.match(groups[0].title,/全部不可用/)
  assert.match(groups[1].title,/无样本/)
  const marked={...rows,sector_rankings:{...noData,reason:'not_applicable'}}
  assert.match(archiveGroups({rows:marked})[1].title,/不适用/)
  assert.equal(groups[1].guidance,'补齐后复检')
  assert.deepEqual(groups[2].items,details.slice(0,2))
  assert.deepEqual(groups[3].items,[details[3]])
  const empty={total:0,usable:0,minimum:0,met:true}
  assert.deepEqual(archiveGroups({rows:{market_indices:empty,sector_rankings:empty,closes:empty}}),[])
})

test('缺报检查开启且无投递证据时提醒核对外部任务，不把聊天交付推断为发布',()=>{
  const ids=['pre_market','intraday','post_market']
  const center={today:gap.trade_date,plans:Object.fromEntries(ids.map(id=>[id,{enabled:true,start_date:null}])),
    report_sessions:[],rows:[{...gap,monitor_enabled:true}],diagnostics:{intraday:{running:false,mcp:null,appointment_at:null}}}
  const check=()=>publicationChecks(center).find(s=>s.id==='intraday').deliveryHint
  assert.match(check(),/聊天/)
  center.diagnostics.intraday.running=true
  assert.equal(check(),'')
  center.diagnostics.intraday={mcp:{first_day:gap.trade_date}}
  assert.equal(check(),'')
})
