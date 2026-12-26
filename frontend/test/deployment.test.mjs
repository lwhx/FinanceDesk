import { test } from 'node:test'
import assert from 'node:assert/strict'
import { backupReminder, diagnosis, shortCommit } from '../src/deployment.ts'
const web={version:'1.1.1',revision:'a'.repeat(40)}
const server={...web, static:web}
test('distinguishes version drift, stale assets, revision drift and unverified builds',()=>{
  assert.equal(diagnosis(web,server),'')
  assert.match(diagnosis(web,null),/读取失败/)
  assert.match(diagnosis(web,{version:'1.0.1'}),/版本不一致/)
  assert.match(diagnosis(web,{...server,static:{version:'1.1.0'}}),/容器内/)
  assert.match(diagnosis({...web,revision:'b'.repeat(40)},server),/不同构建/)
  assert.match(diagnosis(web,{...server,static:null}),/构建信息/)
  assert.match(diagnosis(web,{...server,revision:null}),/无法核实/)
  assert.equal(shortCommit('invalid'),'未标记')
  assert.equal(shortCommit(web.revision),'aaaaaaaaa')
})
test('local backup reminders distinguish disabled, never backed up and stale',()=>{
  const backup={enabled:true,configured:true,age_days:2,last_success:10000,stale:false}
  assert.equal(backupReminder(backup),'')
  assert.match(backupReminder({...backup,enabled:false}),/未启用/)
  assert.match(backupReminder({...backup,last_success:null}),/暂无已验证/)
  assert.match(backupReminder({...backup,stale:true,age_days:7}),/7 天/)
  assert.match(backupReminder({...backup,age_days:-1}),/检查时钟/)
})
