<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { NCard, NAlert, NButton } from 'naive-ui'
import { api, type ReportEnvelope, type ReportIndex } from '../api'
import ReportQuality from './ReportQuality.vue'
import SessionTabs from './SessionTabs.vue'
import { sessionInfo, type MarketSession } from '../marketSessions'

interface Plan { trade_date:string; versions:number[]; confirmation:string }
const query=new URLSearchParams(location.search)
const session=ref<MarketSession>(query.get('test')==='1'?sessionInfo(query.get('report_type')).id:'post_market')
const plans = ref<Plan[]>([])
const rows = ref<ReportIndex[]>([])
const detail = ref<ReportEnvelope>()
const busy = ref(false)
const message = ref('')
const error = ref('')
const page = ref(0)
const size = 50
const day = ref('')
const version = ref('')
const emit = defineEmits<{ migrated: []; backup: [] }>()

async function open(date:string, v='') {
  busy.value = true
  error.value = ''
  day.value = date
  detail.value = undefined
  try {
    const res = await api<ReportEnvelope>('/reports/'+encodeURIComponent(date)+'?test=true&report_type='+session.value+(v?'&version='+encodeURIComponent(v):''))
    detail.value = res
    version.value = String(res.version)
    history.replaceState(null,'','?test=1&report_type='+session.value+'&date='+encodeURIComponent(date)+'&version='+res.version)
  } catch { error.value = '测试报告不存在，请核对日期、版本或待迁移记录。' }
  finally { busy.value = false }
}
async function selectSession(id:MarketSession) {
  session.value=id
  page.value=0
  detail.value=undefined
  day.value=version.value=message.value=''
  rows.value=[]
  history.replaceState(null,'','?test=1&report_type='+id)
  await load()
}
async function load() {
  busy.value = true
  error.value = ''
  try {
    const [pending, list] = await Promise.all([api<Plan[]>('/test-migrations'),
      api<ReportIndex[]>('/reports?test=true&report_type='+session.value+'&limit=51&offset='+page.value*size)])
    plans.value = pending
    rows.value = list
  } catch { error.value = '加载失败，请刷新重试。' }
  finally { busy.value = false }
}
async function move(plan: Plan) {
  if (!window.confirm('将 '+plan.trade_date+' 的 '+plan.versions.length+' 个标记版本移入测试区？原文及版本号保留，正式版本不移动。')) return
  busy.value = true
  error.value = message.value = ''
  try {
    await api('/test-migrations',{ trade_date:plan.trade_date, confirmation:plan.confirmation })
    message.value = '迁移完成，已保留原始日报、时间和版本号。'
    emit('migrated')
    page.value=0
    await load()
    await open(plan.trade_date)
  } catch { error.value = '迁移未完成，请刷新预览并检查是否存在版本冲突。' }
  finally { busy.value = false }
}
function download() {
  const url = URL.createObjectURL(new Blob([JSON.stringify(detail.value?.report,null,2)],{type:'application/json'}))
  const a = document.createElement('a')
  a.href = url
  a.download = 'financedesk-test-'+day.value+'-'+session.value+'-v'+version.value+'.json'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
onMounted(async()=>{
  const q = new URLSearchParams(location.search)
  await load()
  if(q.get('test')==='1' && q.get('date')) await open(q.get('date')!,q.get('version')||'')
})
</script>
<template>
  <SessionTabs :active="session" :disabled="busy" @select="selectSession"/>
  <n-alert type="info">测试版单独编号，仅用于联调。系统管理中导入或 MCP 投递时设置 is_test 为 true。</n-alert>
  <n-alert v-if="error" type="error">{{error}}</n-alert>
  <n-alert v-if="message" type="success">{{message}}</n-alert>
  <n-card v-if="session==='post_market'&&plans.length" class="panel" title="历史测试报告迁移预览">
    <n-alert type="warning" title="迁移前请备份并核对测试标记">
      这些版本已暂停参与正式统计，对应日期的盘后正式报告暂不能入库。迁移只移动下列测试版本，保留原文、时间及版本号。
      迁移后可另行补录正式报告，不会自动补报或发送日报。
      <n-button size="tiny" :disabled="busy" @click="emit('backup')">查看备份与恢复</n-button>
    </n-alert>
    <div v-for="p in plans" :key="p.trade_date" class="table-tools">
      <strong>{{p.trade_date}}</strong><span>V{{p.versions.join('、V')}}</span>
      <n-button :disabled="busy" size="small" @click="move(p)">确认迁移</n-button>
    </div>
  </n-card>
  <n-card class="panel" :title="sessionInfo(session).title+' · 测试日报'">
    <template #header-extra><n-button size="small" :disabled="busy" @click="load">刷新</n-button></template>
    <div class="table-tools">
      <select aria-label="测试日期" v-model="day" :disabled="busy" @change="open(day)">
        <option disabled value="">选择测试日期</option>
        <option v-if="day&&!rows.some(r=>r.trade_date===day)" :value="day">{{day}}</option>
        <option v-for="r in rows.slice(0,size)" :key="r.trade_date">{{r.trade_date}}</option>
      </select>
      <select v-if="detail" aria-label="测试版本" v-model="version" :disabled="busy" @change="open(day,version)">
        <option v-for="r in detail.history" :key="r.version" :value="String(r.version)">V{{r.version}}</option>
      </select>
      <n-button v-if="detail" size="small" @click="download">导出测试 JSON</n-button>
      <n-button v-if="page" size="small" :disabled="busy" @click="page--;load()">上一页</n-button>
      <n-button v-if="rows.length>size" size="small" :disabled="busy" @click="page++;load()">下一页</n-button>
    </div>
    <p v-if="!rows.length&&!busy" class="muted">{{plans.length && session==='post_market' ? '测试区暂无已迁入的日报，待迁移版本见上方预览。' : '暂无测试日报'}}</p>
    <details v-if="detail"><summary>查看归档原文</summary><pre>{{JSON.stringify(detail.report,null,2)}}</pre></details>
  </n-card>
  <ReportQuality v-if="detail" :quality="detail.quality"/>
</template>
<style scoped>
select { color:inherit;background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:7px }
pre { max-height:36vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere }
summary { cursor:pointer }
</style>
