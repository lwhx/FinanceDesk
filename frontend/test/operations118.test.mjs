import test from 'node:test'
import assert from 'node:assert/strict'
import {calendarAudit,evidenceState} from '../src/calendarAudit.ts'
import {gapDraft,openDraft,draftKey} from '../src/gapDraft.ts'
import {classifyGaps,gapBatches} from '../src/marketRepair.ts'
import {backupStatus} from '../src/readiness.ts'

test('year boundary separates unknown days, incomplete evidence and confirmed closures',()=>{
  const now=Date.parse('2026-12-30T09:00:00+08:00')
  const first={trade_date:'2026-12-30',is_open:1,provider:'公告',tool:'交易所',acquired_at:'2026-12-29T10:00:00+08:00'}
  const old={trade_date:'2026-12-31',is_open:0,provider:null,tool:null,acquired_at:null}
  const invalid={...first,trade_date:'2027-01-01',tool:'未知'}
  const [a,b]=calendarAudit({start_date:'2026-12-30',end_date:'2027-01-02',
    missing:['2027-01-02'],sources:[first,old,invalid]},now)
  assert.deepEqual([a.known,a.recorded,a.noSource,a.missing],[2,1,[old],[]])
  assert.deepEqual([b.known,b.recorded,b.invalid,b.missing],[1,0,[invalid],['2027-01-02']])
  for(const acquired_at of ['2027-01-01T13:00:00+08:00','2026-12-20T11:22:33','bad',null])
    assert.equal(evidenceState({...first,acquired_at},now),'invalid')
})

test('classification draft binds scope, preserves evidence and refuses stale exemptions',()=>{
  const scope={id:7,created_at:'a',start_date:'2026-12-01',end_date:'2026-12-22',
    symbols:[{market:'SZ',code:'000823'},{market:'SH',code:'588710'}]}
  const key=draftKey(scope)
  assert.equal(key,draftKey({...scope,symbols:scope.symbols.slice().reverse()}))
  const items=[{symbol:'SZ000823',day:'2026-12-22',reasons:['close_missing']}]
  const text='SZ000823,2026-12-22,停牌,公告357'
  const saved=gapDraft(key,items,text)
  for(const patch of [{id:0},{created_at:'new'},{start_date:'2026-12-02'},{symbols:scope.symbols.slice(1)}])
    assert.throws(()=>openDraft(draftKey({...scope,...patch}),items,saved))
  for(const value of ['','未知','暂无','—','N/A'])assert.throws(()=>gapDraft(key,items,text.replace('公告357',value)))
  const draft=openDraft(key,items,saved)
  assert.equal(draft.raw,text)
  assert.deepEqual(draft.stale,[])
  assert.equal(gapBatches(items).requests.length,1)
  const applied=gapBatches(classifyGaps(items,draft.raw))
  assert.equal(applied.review[0].evidence,'公告357')
  assert.equal(applied.requests.length,0)
  const changed=[{...items[0],reasons:['close_missing','volume_conflict']}]
  assert.deepEqual(openDraft(key,changed,saved).stale,[1])
  assert.throws(()=>classifyGaps(changed,draft.raw))
})

test('backup reminder follows server time, scope and retry state',()=>{
  const state={checked_at:'2026-12-27T12:00:00Z',local:{count:2,snapshot:'a',latest:Date.parse('2026-11-25')/1000},
    policy:{mode:'local',interval:7},local_history:[{snapshot:'a',verified:true,at:'2026-11-25T12:00:00Z'}],
    local_schedule:{due:true,retry:false,claimed:false}}
  assert.equal(backupStatus(state).ok,false)
  assert.match(backupStatus(state).drill,/已到期/)
  state.local_schedule={due:false,retry:true,next_at:'2026-12-27T12:11:00Z'}
  state.local_history[0].verified=false
  assert.match(backupStatus(state).drill,/下次失败重试.*20:11/)
  state.policy.interval=0
  state.local_history[0].verified=true
  assert.ok(backupStatus(state).ok)
  assert.match(backupStatus(state).drill,/快照已满 30 天.*演练已满 30 天/)
  state.local.snapshot='new'
  assert.equal(backupStatus(state).ok,false)
  assert.match(backupStatus(state).drill,/快照已变化/)
})
