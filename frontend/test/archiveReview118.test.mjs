import test from 'node:test'
import assert from 'node:assert/strict'
import {reviewQueue,alertAudit,archiveScope,reviewPeriod,slotId} from '../src/archiveReview.ts'
import {reportHistory} from '../src/monitor.ts'
import {exclusionNotice} from '../src/marketRepair.ts'

const row=(n,extra={})=>({trade_date:'2026-01-'+String(n).padStart(2,'0'),report_type:'post_market',calendar:'open',
  version:null,overdue:true,in_plan:true,monitor_enabled:true,...extra})
const met={met:true}
const broken={met:false,failed:['closes'],zero_usable:['closes'],warnings:2,exclusions:3}
test('published versions are pinned through all pages including unreadable reports',async()=>{
  const rows=Array.from({length:11},(_,i)=>row(i+1,{version:1}))
  const d={rows,market_revision:'a',start_date:'2026-01-01',end_date:'2026-01-11'}
  const pages=rows.map((r,i)=>({...r,quality:i===10?null:met}))
  const read=async url=>{
    const q=new URL(url,'https://example.org').searchParams
    assert.equal(q.get('acceptance'),'true')
    const off=Number(q.get('offset'))
    if(off)assert.equal(q.get('snapshot'),'abc')
    return {items:pages.slice(off,off+10),snapshot:'abc',more:!off}
  }
  const results=await reviewPeriod(d,read,()=>true)
  assert.equal(results.size,11)
  assert.match(reviewQueue(rows,results)[0].note,/无法解析/)
  assert.equal(await reviewPeriod(d,read,()=>false),undefined)
  assert.notEqual(archiveScope(d),archiveScope({...d,market_revision:'b'}))
  await assert.rejects(reviewPeriod(d,async url=>({...await read(url),more:false}),()=>true))
  pages[10].version=2
  await assert.rejects(reviewPeriod(d,read,()=>true))
})
test('one action per slot, migration first and no unconfirmed backfill',()=>{
  const rows=[row(1),row(2,{migration_pending:true,version:2}),row(3,{version:1}),
    row(4,{gap_kind:'unconfirmed'}),row(5,{schedule:{}}),row(6,{calendar:'closed'})]
  const results=new Map(rows.map(r=>[slotId(r),broken]))
  const queue=reviewQueue(rows,new Map([...results].filter(([id])=>!id.endsWith('/'))))
  assert.deepEqual(queue.map(t=>t.action),['补报','迁移核对','复检修订','核对预约'])
  assert.match(queue[2].note,/收盘价无可用记录/)
})
test('alerts and confirmed gaps do not share the same denominator',()=>{
  const rows=[row(1,{missing_alert:true}),row(2,{missing_alert:true,gap_kind:'unconfirmed'}),
    row(3,{missing_alert:true,version:1,archive_source:'mcp'}),row(4)]
  const a=alertAudit({rows,today:'2026-01-08',plans:{pre_market:{},post_market:{enabled:true},intraday:{}}})[2]
  assert.equal(a.alerts,3)
  assert.equal(a.missing,1)
  assert.equal(a.unconfirmed,1)
  assert.equal(a.automatic,1)
  assert.match(a.advice,/监控窗口/)
})
test('notification counts exclude tests, other sessions and duplicate versions',()=>{
  const r={trade_date:'2026-01-05',channel:'serverchan',kind:'report',report_type:'post_market',status:'accepted',version:2}
  const h=reportHistory({report_diagnostics:{post_market:r},notifications:[r,{...r,kind:'test',version:9},
    {...r,report_type:'intraday',version:5},{...r,version:1},{...r,version:1}]},'post_market')
  assert.equal(h.accepted,2)
  assert.equal(h.older.version,1)
})
test('stock reasons stay separate from omissions in the same security snapshot',()=>{
  const text=exclusionNotice({trade_date:'2026-01-05',version:1,reasons:['unverified','invalid_close'],
    by_section:{stock_daily:['unverified'],portfolio_snapshot:['invalid_close']}})
  assert.match(text,/个股行情.*未核实.*持仓快照.*收盘价/)
  assert.doesNotMatch(text.split('持仓快照')[0],/收盘价缺失/)
})
