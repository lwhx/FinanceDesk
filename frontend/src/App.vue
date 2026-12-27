<script setup lang="ts">
import { ref, computed, nextTick, defineAsyncComponent, onMounted, onBeforeUnmount } from 'vue'
import {repairDestination,type PublicationData} from './publications'
import { dailySeries } from './marketSeries'
import { stamp } from './time'
import { beijingToday } from './portfolio'
import { NConfigProvider,NGlobalStyle,NButton,NInput,NCard,NTag,NAlert,NSpin,darkTheme } from 'naive-ui'
import { api, downloadReport, advanceApiSession, ApiError, type ReportIndex, type ReportEnvelope, type Receipt, type Stock, type StockEntry } from './api'
import { nav, labels, pageSections, qualityLabels } from './sections'
import SectionPanel from './components/SectionPanel.vue'
import SessionTabs from './components/SessionTabs.vue'
import { sessions, sessionInfo, sessionTitle, type MarketSession } from './marketSessions'
import { version as webVersion } from '../package.json'
import { diagnosis, shortCommit, backupReminder, type Runtime } from './deployment'
declare const __BUILD_REVISION__:string|null
const web={version:webVersion,revision:__BUILD_REVISION__}
const DeploymentPanel=defineAsyncComponent(()=>import('./components/DeploymentPanel.vue'))
const linkedViews=['history','governance','publications','monitor']
const RecheckPanel=defineAsyncComponent(()=>import('./components/RecheckPanel.vue'))
const PublicationCenter=defineAsyncComponent(()=>import('./components/PublicationCenter.vue'))
const ScheduledReports=defineAsyncComponent(()=>import('./components/ScheduledReports.vue'))
const center=ref<{refresh:()=>Promise<void>}>()
const backfill=ref<{day:string;session:MarketSession}>()
const fillPanel=ref<HTMLElement>()
const reviewTarget=ref<{trade_date:string;version:number;report_type:MarketSession}>()
const reviewVisit=ref(0)
function reviewSlot(day:string,version:number,session:MarketSession){
  navigate('governance')
  reviewTarget.value={trade_date:day,version,report_type:session}
  reviewVisit.value++
}
let backfillRequest=0
async function prepareBackfill(day:string,session:MarketSession) {
  const id=++backfillRequest
  backfill.value=undefined
  notice.value='正在核对 '+day+' 日历和正式版本…'
  try{
    const data=await api<PublicationData>('/publications?days=1&end_date='+encodeURIComponent(day))
    if(id!==backfillRequest||menu.value!=='publications')return
    const row=data.rows.find(r=>r.trade_date===day&&r.report_type===session)
    if(!row)throw Error()
    const target=repairDestination(row)
    if(target==='test'){navigate('test');notice.value=day+' 存在待迁移测试稿，请先核对备份和版本。';return}
    if(target==='calendar'){openCalendar(Number(day.slice(0,4)));notice.value=day+' 日历未知，请先核对。';return}
    if(target==='closed'){notice.value=day+' 为休市日，无需补报。';return}
    if(target==='scheduled'){notice.value=day+' 已有预约，请先核对投递计划。';return}
    if(target==='revision'){reviewSlot(day,row.version!,session);notice.value=day+' '+sessionTitle(session)+' 已归档 V'+row.version+'，请在质量明细中修订。';return}
    backfill.value={day,session}
    notice.value=''
  }catch{if(id===backfillRequest&&menu.value==='publications')notice.value='未能确认归档状态，请重试。';return}
  await nextTick()
  fillPanel.value?.scrollIntoView({block:'center'})
}
async function centerChanged() {
  void center.value?.refresh()
  const seq=reportRequest
  await refreshIndex()
  if(!logged.value || seq!==reportRequest || reportBusy.value || indexError.value)return
  if(!selectedDate.value && reports.value[0]) {
    selectedDate.value=reports.value[0].trade_date
    selectedSession.value=reports.value[0].report_type
  }
  // Keep explicit historical versions pinned while refreshing their day and session tabs.
  if(selectedDate.value)await loadDetail()
}
function backfilled(receipt:Receipt) {
  backfill.value=undefined
  notice.value=receipt.status==='duplicate'?'其他入口已归档相同版本，未重复发送。':receipt.trade_date+' '+sessionTitle(receipt.report_type)+' 已补入正式区。'
  centerChanged()
}
const UpgradeChecklist=defineAsyncComponent(()=>import('./components/UpgradeChecklist.vue'))
const MarketTasks=defineAsyncComponent(()=>import('./components/MarketTasks.vue'))
const MarketGaps=defineAsyncComponent(()=>import('./components/MarketGaps.vue'))
const MarketImport=defineAsyncComponent(()=>import('./components/MarketImport.vue'))
const ReportImport=defineAsyncComponent(()=>import('./components/ReportImport.vue'))
const TestArchive=defineAsyncComponent(()=>import('./components/TestArchive.vue'))
const ReportQuality=defineAsyncComponent(()=>import('./components/ReportQuality.vue'))
const CandlePanel=defineAsyncComponent(()=>import('./components/CandlePanel.vue'))
const MarketOverview=defineAsyncComponent(()=>import('./components/MarketOverview.vue'))
const MarketChart=defineAsyncComponent(()=>import('./components/MarketChart.vue'))
const BackupPanel=defineAsyncComponent(()=>import('./components/BackupPanel.vue'))
const openingDate=ref<string>()
const TradeJournal=defineAsyncComponent(()=>import('./components/TradeJournal.vue'))
const PortfolioPanel=defineAsyncComponent(()=>import('./components/PortfolioPanel.vue'))
const ObservationPanel=defineAsyncComponent(()=>import('./components/ObservationPanel.vue'))
const PeriodReportPanel=defineAsyncComponent(()=>import('./components/PeriodReportPanel.vue'))
const BacktestPanel=defineAsyncComponent(()=>import('./components/BacktestPanel.vue'))
const MonitorPanel=defineAsyncComponent(()=>import('./components/MonitorPanel.vue'))
const SetupWizard=defineAsyncComponent(()=>import('./components/SetupWizard.vue'))
const GeneralSettings=defineAsyncComponent(()=>import('./components/GeneralSettings.vue'))
const NotificationSettings=defineAsyncComponent(()=>import('./components/NotificationSettings.vue'))
const McpSettings=defineAsyncComponent(()=>import('./components/McpSettings.vue'))

const dark=ref(localStorage.getItem('financedesk-theme')==='dark')
function theme(){dark.value=!dark.value;localStorage.setItem('financedesk-theme',dark.value?'dark':'light')}
const username=ref('admin'),password=ref(''), logged=ref(false),checking=ref(true),busy=ref(false)
const needsSetup=ref(false),requireSetupToken=ref(false),detectedOrigin=ref('')
const siteName=ref('FinanceDesk'),siteTimezone=ref('Asia/Shanghai'),systemTab=ref('general')
const error=ref(''),notice=ref(''), menu=ref('home'),mobileNav=ref(false)
const selectedSession=ref<MarketSession>('post_market'),dayRows=ref<ReportIndex[]>([])
const logSession=ref(''),logTest=ref('')
const session=computed(()=>sessionInfo(selectedSession.value))
const reports=ref<ReportIndex[]>([]), selectedDate=ref(''), version=ref(''), detail=ref<ReportEnvelope|null>(null)
const search=ref(''),results=ref<Stock[]>([]),stockEntries=ref<StockEntry[]>([]),activeStock=ref<Stock|null>(null)
const logs=ref<unknown[]>([]), calendar=ref<unknown[]>([]), year=ref(beijingToday().slice(0,4))
const today=ref(beijingToday())
const stockPage=ref(0),stockMore=ref(false),stockBusy=ref(false),stockSize=30
const reportBusy=ref(false),searchBusy=ref(false),searchDone=ref(false)
const server=ref<Runtime|null>(null),probing=ref(false),checked=ref(false)
const deploymentIssue=computed(()=>checked.value?diagnosis(web,server.value):'')
const backupWarning=computed(()=>backupReminder(server.value?.backup))
const pending=computed(()=>server.value?.pending_tests)
let marketRevision:string|undefined
let probeId=0,probeTimer:ReturnType<typeof setInterval>|undefined
async function checkVersion(){
  if(!logged.value)return
  const seq=++probeId
  probing.value=true
  try{
    const data=await api<Runtime>('/runtime?details=true')
    if(seq!==probeId)return
    server.value=data?.version?data:null
    if(data?.market_revision){
      const changed=marketRevision!==undefined && marketRevision!==data.market_revision
      marketRevision=data.market_revision
      if(changed)void invalidateMarket()
    }
  }catch{if(seq===probeId)server.value=null}
  finally{if(seq===probeId){probing.value=false;checked.value=true}}
}
function afterMigration(){
  void checkVersion()
  void loadReports().catch(fail)
}
function onVisible(){
  if(document.visibilityState!=='visible'||!logged.value)return
  today.value=beijingToday()
  void checkVersion()
  void refreshIndex()
}
function reloadPage(){window.location.reload()}
let systemRequest=0,reportRequest=0,stockRequest=0,searchRequest=0,sessionEpoch=0
function clearSession(){
  marketRevision=undefined
  backfill.value=undefined;probeId++;indexRequest++;server.value=null;checked.value=false;probing.value=false
  selectedSession.value='post_market';dayRows.value=[];logSession.value='';logTest.value=''
  advanceApiSession();sessionEpoch++;reportRequest++;stockRequest++;searchRequest++
  logged.value=false;detail.value=null;reports.value=[]
  stockEntries.value=[];results.value=[];logs.value=[];calendar.value=[];activeStock.value=null;stockPage.value=0;stockMore.value=false;stockBusy.value=false
  reportBusy.value=false;searchBusy.value=false;searchDone.value=false;mobileNav.value=false
  selectedDate.value='';version.value='';menu.value='home';notice.value='';search.value='';password.value=''
}
function sessionExpired(){if(logged.value){clearSession();error.value='登录已失效，请重新登录。'}}
const r=computed(()=>detail.value?.report)
const archiveLabel = computed(() => detail.value && r.value
  ? [r.value.trade_date, session.value.title, 'V' + detail.value.version].join(' · ') : '')
const indices=computed(()=>dailySeries(r.value,'market_indices',detail.value?.quality))
const sectors=computed(()=>dailySeries(r.value,'sector_rankings',detail.value?.quality))
const currentTitle=computed(()=>nav.flatMap(x=>x.items).find(x=>x.id===menu.value)?.label||'市场总览')
const summary=computed(()=>{
  const value=r.value?.market_summary
  return value&&typeof value==='object'&&'conclusion' in value&&typeof value.conclusion==='string'?value.conclusion:'暂无市场结论'
})
const verified=(key:string)=>r.value?.data_quality[key]?.status==='verified'
const headlineMetrics=computed(()=>{
  const cards = selectedSession.value==='pre_market'
    ? [['news','盘前资讯'],['market_events','事件日历'],['risk_alerts','风险提示']]
    : selectedSession.value==='intraday'
      ? [['market_indices','已核实指数'],['sector_rankings','已核实板块'],['stock_research','个股观点']]
      : [['market_indices','已归档指数'],['portfolio_snapshot','已归档持仓'],['tomorrow_watchlist','明日观察条目']]
  return cards.map(([key,title])=>{
    const values=r.value?.[key]
    const status=r.value?.data_quality[key]?.status
    const stats=key==='market_indices'||key==='sector_rankings'?detail.value?.quality.statistics[key]:undefined
    const count=Array.isArray(values)&&values.length?values.length:verified(key)?0:'—'
    const hint=stats?'可统计 '+stats.usable+' / '+stats.total:qualityLabels[status||'']||'未核实'
    const confirmed=selectedSession.value==='intraday'&&stats
    return {title,count:confirmed?stats.usable:count,hint}
  })
})
const highlights=computed(()=>({
  pre_market:['ai_analysis','market_events','news','announcements','stock_research','risk_alerts'],
  intraday:['ai_analysis','stock_research','market_funds','market_sentiment','risk_alerts'],
  post_market:['portfolio_snapshot','tomorrow_watchlist','announcements','dragon_tiger_list','risk_alerts']
})[selectedSession.value])
const showCharts=computed(()=>selectedSession.value==='post_market'||['market_indices','sector_rankings'].some(key=>{
  const rows=r.value?.[key]
  return Array.isArray(rows)&&rows.length>0
}))
function sectionTitle(key:string) {
  if(selectedSession.value!=='post_market'){
    if(key==='ai_analysis')return selectedSession.value==='pre_market'?'盘前研判':'开盘解读'
    if(key==='announcements')return '公告摘要'
  }
  return labels[key]||key
}
const reportReady=computed(()=>!!detail.value&&detail.value.report.trade_date===selectedDate.value&&detail.value.report_type===selectedSession.value)
function fail(e:unknown){
  if(e instanceof ApiError&&e.status===401){if(logged.value)clearSession();error.value='登录已失效，请重新登录。';return}
  error.value=e instanceof Error?e.message:'操作失败'
}
let indexRequest=0
const indexError=ref(false)
async function refreshIndex(){
  const seq=++indexRequest
  try{
    const data=await api<ReportIndex[]>('/reports?limit=200&report_type=all')
    if(seq!==indexRequest||!logged.value)return
    indexError.value=false
    reports.value=data.filter((row,i)=>!i||row.trade_date!==data[i-1].trade_date)
  }catch{if(seq===indexRequest)indexError.value=true}
}
async function goLatest(){
  const seq=++reportRequest
  reportBusy.value=true
  try {
    await refreshIndex()
    if(seq!==reportRequest||!logged.value)return
    if(indexError.value){error.value='最新报告查询失败，请重试。';return}
    const latest=reports.value[0]
    if(!latest){error.value='暂无正式报告。';return}
    selectedDate.value=latest.trade_date
    selectedSession.value=latest.report_type
    version.value=''
    await loadDetail()
  }finally{if(seq===reportRequest)reportBusy.value=false}
}
async function loadReports(preferred?:string, preferredVersion?:string, preferredSession?:MarketSession){
  const seq=++reportRequest
  indexRequest++;indexError.value=false
  const data=await api<ReportIndex[]>('/reports?limit=200&report_type=all')
  if(seq!==reportRequest||!logged.value)return
  reports.value=data.filter((row,i)=>!i||row.trade_date!==data[i-1].trade_date)
  const day=preferred||selectedDate.value||data[0]?.trade_date||''
  selectedSession.value=preferredSession||(!preferred&&!selectedDate.value?data[0]?.report_type:undefined)||selectedSession.value
  selectedDate.value=day
  version.value=preferredVersion&&/^[1-9][0-9]*$/.test(preferredVersion)?preferredVersion:''
  await loadDetail()
}
async function loadDetail(){
  const seq=++reportRequest
  error.value='';detail.value=null;dayRows.value=[]
  if(!logged.value||!selectedDate.value){reportBusy.value=false;return}
  reportBusy.value=true
  const day=selectedDate.value,v=version.value,session=selectedSession.value
  const date=encodeURIComponent(day)
  const url=new URLSearchParams({date:day,report_type:session})
  try{
    const rows=await api<ReportIndex[]>('/reports?report_type=all&start_date='+date+'&end_date='+date)
    if(seq!==reportRequest)return
    dayRows.value=rows
    if(rows.some(x=>x.report_type===session)){
      const data=await api<ReportEnvelope>('/reports/'+date+'?report_type='+session+(v?'&version='+encodeURIComponent(v):''))
      if(seq!==reportRequest)return
      detail.value=data;version.value=String(data.version)
      url.set('version',String(data.version))
    }else version.value=''
    if(menu.value==='review'||linkedViews.includes(menu.value))url.set('view',menu.value)
    if(menu.value!=='test')history.replaceState(null,'','?'+url)
  }catch(e){if(seq===reportRequest)fail(e)}
  finally{if(seq===reportRequest)reportBusy.value=false}
}
function chooseDate(){version.value='';void loadDetail()}
function selectSession(id:MarketSession){selectedSession.value=id;chooseDate()}
function openReport(day:string, v?:number, session:MarketSession='post_market'){
  selectedSession.value=session
  selectedDate.value=day
  version.value=v?String(v):''
  navigate('review')
  void loadDetail()
}
function loadLinkedReport(){
  void checkVersion()
  const q=new URLSearchParams(location.search)
  if(q.get('test')==='1'){
    menu.value='test'
    return loadReports()
  }
  const day=q.get('date')||undefined
  if(day && q.get('view')==='review')menu.value='review'
  const view=q.get('view')
  if(view && linkedViews.includes(view))menu.value=view
  return loadReports(day,day?q.get('version')||undefined:undefined,
    day||q.has('report_type')?sessionInfo(q.get('report_type')).id:undefined)
}
async function login(){
  error.value='';notice.value='';busy.value=true
  try{
    const res=await api<{username:string;site_name?:string}>('/login',{username:username.value,password:password.value})
    if(res.site_name){siteName.value=res.site_name;document.title=res.site_name}
    advanceApiSession();logged.value=true;password.value='';await loadLinkedReport()
  }
  catch(e){
    if(e instanceof ApiError&&e.status===401)error.value='账户或密码错误'
    else if(e instanceof ApiError&&e.status===409){needsSetup.value=true}
    else fail(e)
  }finally{busy.value=false}
}
function onSetupCompleted(payload:{username:string;site_name:string}){
  needsSetup.value=false
  username.value=payload.username
  siteName.value=payload.site_name||'FinanceDesk'
  document.title=siteName.value
  notice.value='初始化已完成，请使用新创建的管理员账号登录。'
}
function onSiteUpdated(payload:{site_name:string;timezone?:string}){
  siteName.value=payload.site_name||'FinanceDesk'
  if(payload.timezone)siteTimezone.value=payload.timezone
  document.title=siteName.value
}
function onForceRelogin(msg:string){
  clearSession()
  notice.value=msg
}
async function logout(){
  try{await api('/logout',{});clearSession()}
  catch(e){fail(e)}
}
async function searchStocks(){
  if(!search.value.trim())return
  if(linkedViews.includes(menu.value))navigate('stock')
  const seq=++searchRequest;stockRequest++;error.value='';results.value=[];activeStock.value=null;stockEntries.value=[];stockBusy.value=false;stockMore.value=false;searchBusy.value=true;searchDone.value=false;menu.value='stock';mobileNav.value=false
  try{const data=await api<Stock[]>('/stocks?q='+encodeURIComponent(search.value.trim()));if(seq===searchRequest&&logged.value){results.value=data;searchDone.value=true}}
  catch(e){if(seq===searchRequest)fail(e)}
  finally{if(seq===searchRequest)searchBusy.value=false}
}
async function openStock(market:string,code:string,name='',asset_type?:string){
  searchRequest++;searchBusy.value=false;menu.value='stock';mobileNav.value=false;activeStock.value={market,code,name,asset_type};stockPage.value=0
  await loadStockPage()
}
async function loadStockPage(){
  const stock=activeStock.value;if(!stock)return
  const seq=++stockRequest;stockEntries.value=[];stockBusy.value=true;error.value=''
  try{
    const data=await api<StockEntry[]>('/stocks/'+encodeURIComponent(stock.market)+'/'+encodeURIComponent(stock.code)+'?limit='+(stockSize+1)+'&offset='+stockPage.value*stockSize)
    if(seq===stockRequest&&logged.value){stockEntries.value=data.slice(0,stockSize);stockMore.value=data.length>stockSize}
  }catch(e){if(seq===stockRequest)fail(e)}
  finally{if(seq===stockRequest)stockBusy.value=false}
}
async function loadSystem(){
  error.value=''
  const epoch=sessionEpoch
  const seq=++systemRequest
  const q=new URLSearchParams()
  if(logSession.value)q.set('report_type',logSession.value)
  if(logTest.value)q.set('test',logTest.value)
  logs.value=[]
  try{
    const rows=await api<{report_type:string;is_test:number}[]>('/publish-logs?'+q)
    if(seq!==systemRequest||epoch!==sessionEpoch||!logged.value)return
    logs.value=rows.map(r=>({...r,report_type:sessionTitle(r.report_type),is_test:r.is_test?'测试':'正式'}))
    await loadCalendar()
  }catch(e){if(seq===systemRequest&&epoch===sessionEpoch)fail(e)}
}
async function loadCalendar(){
  const epoch=sessionEpoch,requestedYear=year.value
  try{const rows=await api<unknown[]>('/calendar?year='+encodeURIComponent(requestedYear));if(epoch===sessionEpoch&&logged.value&&requestedYear===year.value)calendar.value=rows}catch(e){if(epoch===sessionEpoch)fail(e)}
}
// Calendar and price changes do not create a report version. Keep the
// selected historical version and discard cached quality before reloading.
const chartRange=ref<{start:string;end:string;symbol:string}>()
const VersionChanges=defineAsyncComponent(()=>import('./components/VersionChanges.vue'))
const marketEpoch=ref(0)
async function invalidateMarket(){
  marketEpoch.value++
  await loadDetail()
}
async function marketChanged(){
  marketRevision=undefined
  await Promise.all([invalidateMarket(),loadCalendar(),checkVersion()])
}
const calendarTarget=ref<number>()
function openCalendar(target?:number){
  calendarTarget.value=target
  year.value=target?String(target):beijingToday().slice(0,4)
  calendar.value=[]
  systemTab.value='data'
  navigate('system')
}
function navigate(id:string,initialOpeningDate?:string){
  reviewTarget.value=undefined
  openingDate.value=initialOpeningDate
  if(menu.value==='publications' && id!=='publications' && !reportBusy.value)void centerChanged()
  if(menu.value==='publications' && id!=='publications'){backfillRequest++;backfill.value=undefined}
  if(menu.value==='test' && id!=='test')history.replaceState(null,'',location.pathname)
  const url=new URL(window.location.href)
  if(linkedViews.includes(id)){
    url.searchParams.delete('test')
    url.searchParams.set('view',id)
  }else if(id!=='review')url.searchParams.delete('view')
  else url.searchParams.set('view','review')
  if(id!=='test')history.replaceState(null,'',url)
  if(window.matchMedia('(max-width:850px)').matches)window.scrollTo({top:0})
  if(id!=='stock'){searchRequest++;searchBusy.value=false}
  menu.value=id;mobileNav.value=false;error.value='';notice.value=''
  if(id!=='system')calendarTarget.value=undefined
  if(id==='system')void loadSystem()
  if(id==='monitor'||id==='home')void checkVersion()
}
function closeMobileNav(e:KeyboardEvent){if(e.key==='Escape')mobileNav.value=false}
async function reportSaved(result:Receipt){
  try{
    if(!result.is_test)await loadReports(result.trade_date,undefined,result.report_type)
    await loadSystem()
  }catch(e){fail(e)}
}
async function uploadCalendar(event:Event){
  const target=event.target as HTMLInputElement, file=target.files?.[0];target.value=''
  if(!file)return
  error.value='';notice.value=''
  if(file.size>4*1024*1024){error.value='文件超过 4 MiB';return}
  busy.value=true
  try{
    const payload=JSON.parse(await file.text())
    const result=await api<Record<string,unknown>>('/calendar',payload)
    if(result.success!==true){error.value=String(result.error_code||'导入被拒绝');return}
    notice.value='交易日历已导入'
    await marketChanged()
  }catch(e){fail(e)}finally{busy.value=false}
}
async function exportReport(){
  const d=detail.value
  if(!d)return
  try {
    await downloadReport({trade_date:d.report.trade_date,report_type:d.report_type,version:d.version},false,d.is_test)
  } catch(e){ fail(e) }
}
onMounted(async()=>{
  window.addEventListener('financedesk:unauthorized',sessionExpired)
  window.addEventListener('keydown',closeMobileNav)
  document.addEventListener('visibilitychange',onVisible)
  probeTimer=setInterval(()=>{if(document.visibilityState==='visible'&&logged.value)void checkVersion()},300000)
  try{
    const st=await api<{initialized:boolean;require_setup_token:boolean;site_name?:string;detected_origin?:string}>('/setup/status')
    if(st.site_name){siteName.value=st.site_name;document.title=st.site_name}
    if(!st.initialized){
      needsSetup.value=true
      requireSetupToken.value=!!st.require_setup_token
      detectedOrigin.value=st.detected_origin||window.location.origin
      return
    }
    const sess=await api<{username:string;site_name?:string;timezone?:string}>('/session')
    if(sess.site_name){siteName.value=sess.site_name;document.title=sess.site_name}
    if(sess.timezone)siteTimezone.value=sess.timezone
    advanceApiSession();logged.value=true;await loadLinkedReport()
  }
  catch(e){if(!(e instanceof ApiError&&e.status===401))fail(e)}
  finally{checking.value=false}
})
onBeforeUnmount(()=>{clearInterval(probeTimer);document.removeEventListener('visibilitychange',onVisible);window.removeEventListener('financedesk:unauthorized',sessionExpired);window.removeEventListener('keydown',closeMobileNav)})
</script>
<template>
<n-config-provider :theme="dark?darkTheme:null"><n-global-style/>
<div class="root" :class="{dark}">
  <div v-if="checking" class="login-shell"><n-spin size="large"/></div>
  <SetupWizard v-else-if="needsSetup" :require-setup-token="requireSetupToken" :detected-origin="detectedOrigin" :initial-site-name="siteName" @completed="onSetupCompleted"/>
  <div v-else-if="!logged" class="login-shell">
    <n-card class="login-card"><div class="brand-mark">FD</div><h1>{{siteName}}</h1><p class="muted">个人 AI 投研工作台 · 私有日报档案</p>
      <n-alert v-if="notice" type="success" :show-icon="false" style="margin-bottom:10px">{{notice}}</n-alert>
      <form @submit.prevent="login"><label for="login-name">账户</label><n-input v-model:value="username" :input-props="{id:'login-name',autocomplete:'username'}"/><label for="login-password">密码</label><n-input type="password" v-model:value="password" show-password-on="click" :input-props="{id:'login-password',autocomplete:'current-password'}"/>
      <n-alert v-if="error" type="error" :show-icon="false">{{error}}</n-alert><n-button type="primary" attr-type="submit" block :loading="busy">登录</n-button></form>
      <p class="muted small">仅授权访问。所有财经数据来自已归档报告。</p>
    </n-card>
  </div>
  <div v-else class="layout">
    <aside id="main-navigation" aria-label="主要导航" :class="{open:mobileNav}">
      <div class="brand"><span class="brand-mark">FD</span><div><strong>{{siteName}}</strong><small>个人投研工作台</small></div></div>
      <nav v-for="group in nav" :key="group.group"><h4>{{group.group}}</h4><button v-for="item in group.items" :key="item.id" :class="{active:menu===item.id}" :aria-current="menu===item.id?'page':undefined" @click="navigate(item.id)">{{item.label}}</button></nav>
      <button class="aside-note" @click="navigate('monitor')" title="查看部署诊断">
        <strong>前端 v{{webVersion}} · 后端 {{server?'v'+server.version:checked?'未知':'…'}}</strong>
        <span :class="{drift:deploymentIssue}">构建 {{shortCommit(web.revision)}} {{deploymentIssue?'· 请核对':''}}</span>
        <span>本地归档 · 非实时行情</span>
      </button>
    </aside>
    <button v-if="mobileNav" class="overlay" aria-label="关闭导航" @click="mobileNav=false"></button>
    <main>
      <header class="toolbar">
        <n-button class="mobile-toggle" size="small" :aria-expanded="mobileNav" aria-controls="main-navigation" @click="mobileNav=!mobileNav">菜单</n-button>
        <div class="toolbar-title">{{currentTitle}}</div>
        <form class="search" @submit.prevent="searchStocks"><n-input v-model:value="search" size="small" placeholder="股票代码 / 名称" clearable/><n-button attr-type="submit" size="small" :loading="searchBusy">搜索</n-button></form>
        <n-button size="small" @click="theme">{{dark?'浅色':'深色'}}</n-button><n-button size="small" @click="logout">退出</n-button>
      </header>
      <section class="content">
        <div class="heading"><div><p class="eyebrow">FINANCEDESK / RESEARCH ARCHIVE</p><h1>{{currentTitle}}</h1></div><n-tag size="small">历史归档</n-tag></div>
        <n-alert v-if="error" type="error" closable @close="error=''">{{error}}</n-alert>
        <n-alert v-if="deploymentIssue" type="warning" class="panel">
          {{deploymentIssue}}
          <n-button size="tiny" @click="checkVersion">重查版本</n-button>
          <n-button size="tiny" @click="reloadPage">重新加载</n-button>
        </n-alert>
        <UpgradeChecklist v-if="menu==='home'||menu==='monitor'" :server="server" :web="web" :checking="probing"
          :timezone="siteTimezone" :home="menu==='home'" @refresh="checkVersion" @go="navigate" @calendar="openCalendar"
          @settings="systemTab=$event;navigate('system')"/>
        <template v-if="menu==='monitor'">
          <n-alert v-if="pending?.days" type="warning" class="panel" title="有历史测试稿待迁移">
            {{pending.days}} 个日期、{{pending.versions}} 个版本，最早为 {{pending.first}}。涉及日期的盘后正式稿暂不能入库。请先核对测试标记并备份，迁移后仍需补录正式稿。
            <n-button size="tiny" @click="navigate('test')">查看待迁移记录</n-button>
          </n-alert>
          <n-alert v-if="backupWarning" :type="server?.backup?.stale?'warning':'info'" class="panel" :show-icon="false">
            {{backupWarning}}。仅根据本站 WebDAV 记录判断。
            <n-button size="tiny" @click="systemTab='backup';navigate('system')">备份与恢复</n-button>
          </n-alert>
        </template>
        <n-alert v-if="notice" type="success" closable @close="notice=''">{{notice}}</n-alert>
        <template v-if="!['publications','governance','stock','system','trades','verification','period','backtest','monitor','history','test'].includes(menu)">
        <SessionTabs :active="selectedSession" :rows="dayRows" :busy="reportBusy" @select="selectSession"/>
        <div class="datebar">
          <label>报告日期 <select v-model="selectedDate" @change="chooseDate"><option v-if="!reports.length" value="">暂无日报</option><option v-if="selectedDate&&!reports.some(x=>x.trade_date===selectedDate)" :value="selectedDate">{{selectedDate}}</option><option v-for="d in reports" :key="d.trade_date" :value="d.trade_date">{{d.trade_date}}</option></select></label>
          <label>指定日期 <input class="archive-date" type="date" v-model="selectedDate" :max="today" @change="chooseDate"></label><n-button size="small" :disabled="!selectedDate" @click="chooseDate">刷新当日版本</n-button>
          <n-button size="small" type="primary" secondary :disabled="reportBusy" @click="goLatest">查看最新报告</n-button>
          <label v-if="detail">版本 <select v-model="version" @change="loadDetail"><option v-for="v in detail.history" :key="v.version" :value="String(v.version)">V{{v.version}}{{v.version===detail.latest_version?'（最新）':''}}</option></select></label>
          <span v-if="detail" class="muted small">入库 {{stamp(detail.saved_at,siteTimezone)}} ({{siteTimezone}})</span>
          <n-button v-if="detail" size="small" @click="exportReport">导出 JSON</n-button>
        </div>
        <p v-if="indexError" class="muted">日期列表更新失败，可点击「查看最新报告」重试。</p>
        <p v-else-if="reports[0] && (reports[0].trade_date>selectedDate || (reports[0].trade_date===selectedDate && reports[0].report_type===selectedSession && detail && reports[0].latest_version>detail.version))" class="muted">当前为历史版本。最新报告为 {{reports[0].trade_date}} · {{sessionTitle(reports[0].report_type)}} V{{reports[0].latest_version}}。</p>
        <p v-if="menu!=='home'&&!detail&&!reportBusy&&selectedDate&&!error" class="muted">{{selectedDate}} · {{session.title}} 尚未归档</p>
        </template>
        <KeepAlive :key="marketEpoch" :max="2">
          <RecheckPanel :key="reviewTarget?reviewVisit:0" :target="reviewTarget" @changed="centerChanged" v-if="menu==='history'||menu==='governance'" :governance="menu==='governance'" @open="openReport"/>
        </KeepAlive>
        <MarketTasks @changed="marketChanged" v-if="menu==='governance'" :positions="r?.portfolio_snapshot" :report-date="r?.trade_date" @import="openCalendar()"/>
        <MarketGaps :key="'governance'+marketEpoch" v-if="menu==='governance'" @import="systemTab='data';navigate('system')"/>
        <VersionChanges v-if="menu==='review'&&detail&&!detail.is_test&&detail.version>1" :current="detail" :key="selectedDate+selectedSession+detail.version"/>
        <ReportQuality v-if="menu==='review'&&detail" :identity="{trade_date:detail.report.trade_date,report_type:detail.report_type,version:detail.version}" :quality="detail.quality"/>
        <template v-if="menu==='test'"><TestArchive @calendar="openCalendar" @backfill="navigate('publications');prepareBackfill($event,'post_market')" @governance="navigate('governance')" @migrated="afterMigration" @backup="systemTab='backup';navigate('system')"/></template>
        <template v-else-if="menu==='home'">
          <n-card v-if="!reportReady" class="panel"><h2>{{reportBusy?'正在加载日报':selectedDate?session.title+'尚未归档':'等待第一份日报'}}</h2><p class="muted">{{reportBusy?'正在读取指定日期及版本。':selectedDate?'请核对日期、报告版本或查看历史报告。未入库时不展示旧行情。':'请先在系统管理导入交易日历，再通过 MCP 或 JSON 导入日报。'}}</p><n-button v-if="selectedDate&&!reportBusy" size="small" @click="navigate('history')">查看历史报告</n-button><n-button @click="navigate('system')" type="primary">前往系统管理</n-button></n-card>
          <template v-else-if="r">
            <section class="hero"><div class="eyebrow">{{session.title}} · 核心结论</div><h2>{{summary}}</h2><p>{{r.trade_date}} · 北京时间 {{stamp(r.generated_at)}} 生成 · {{qualityLabels[r.data_quality.market_summary?.status]||'未核实'}}</p></section>
            <div class="metrics">
              <div v-for="card in headlineMetrics" :key="card.title">
                <span>{{card.title}}</span><strong>{{card.count}}</strong><small class="muted">{{card.hint}}</small>
              </div>
            </div>
            <MarketOverview :key="r.trade_date+selectedSession+version" :indices="indices" :sectors="sectors"/>
            <div v-if="showCharts" class="charts">
              <MarketChart :data="indices" section="market_indices" :quality="detail?.quality" title="指数涨跌幅" :dark="dark" :verified="verified('market_indices')"/>
              <MarketChart :data="sectors" section="sector_rankings" :quality="detail?.quality" title="板块涨跌幅" :dark="dark" :verified="verified('sector_rankings')"/>
            </div>
            <SectionPanel v-for="key in highlights" :key="key" :title="sectionTitle(key)" :section="key" :archive="archiveLabel" :data="r[key]" :quality="r.data_quality[key]" @stock="openStock"/>
          </template>
        </template>
        <template v-else-if="menu==='stock'"><n-card class="panel" title="查询已归档个股"><p class="muted">按名称或代码查找已归档证券，也可用六位代码查找已补充日线。</p><div v-if="searchBusy" class="empty">正在查询…</div><div v-else-if="searchDone&&!results.length" class="empty">没有符合条件的已归档股票</div><div class="stock-results"><n-button v-for="s in results" :key="s.market+s.code+s.name" @click="openStock(s.market,s.code,s.name)">{{s.name||s.code}} · {{s.market}}{{s.code}}</n-button></div></n-card><CandlePanel @review="reviewSlot" @supplement="systemTab='data';navigate('system')" @range="chartRange=$event" :key="marketEpoch" v-if="activeStock" :stock="activeStock" :entries="stockEntries" :dark="dark"/><MarketGaps :key="'stock'+marketEpoch" :range="chartRange" v-if="activeStock" :stock="activeStock" @import="systemTab='data';navigate('system')"/><n-card v-if="activeStock" class="panel" :title="activeStock.name||activeStock.market+activeStock.code"><p class="muted">最新有效报告中的历史记录 · 每页 30 条</p><div v-if="!stockEntries.length" class="empty">{{stockBusy?'正在查询':'暂无归档记录'}}</div><SectionPanel v-for="(entry,i) in stockEntries" :key="i" :title="entry.trade_date+' · '+sessionTitle(entry.report_type)+' · '+(labels[entry.section]||entry.section)+' · V'+entry.version" :data="[entry.data]" :section="entry.section" :quality="entry.quality"/><div class="pager"><n-button size="small" :disabled="stockPage===0||stockBusy" @click="stockPage--;loadStockPage()">上一页</n-button><span>第 {{stockPage+1}} 页</span><n-button size="small" :disabled="!stockMore||stockBusy" @click="stockPage++;loadStockPage()">下一页</n-button></div></n-card></template>
        <template v-else-if="menu==='watch'"><SectionPanel v-if="r" title="所选日报的明日观察" :data="r.tomorrow_watchlist" :quality="r.data_quality.tomorrow_watchlist" @stock="openStock"/><ObservationPanel @governance="navigate('governance')" :key="selectedSession+marketEpoch" :session="selectedSession" :fixed-date="selectedDate" @stock="openStock" @report="openReport" @history="navigate('verification')"/></template>
        <template v-else-if="menu==='verification'"><ObservationPanel :key="marketEpoch" @governance="navigate('governance')" :session="selectedSession" :default-date="selectedDate" @stock="openStock" @report="openReport"/></template>
        <template v-else-if="menu==='period'"><PeriodReportPanel @calendar="openCalendar" @backfill="navigate('publications');prepareBackfill($event,'post_market')" :key="marketEpoch" :dark="dark" :default-date="selectedDate" @stock="openStock" @report="openReport"/></template>
        <template v-else-if="menu==='backtest'"><BacktestPanel @governance="navigate('governance')" :dark="dark" @stock="openStock"/></template>
        <template v-else-if="menu==='trades'"><TradeJournal :opening-date="openingDate" @stock="openStock"/></template>
        <template v-else-if="menu==='portfolio'"><p v-if="selectedSession!=='post_market'" class="muted">持仓估值按正式盘后复盘的收盘价计算，下方单独展示{{session.title}}中的原始快照。</p><PortfolioPanel :market-epoch="marketEpoch" :report-date="selectedDate" :report-version="selectedSession==='post_market'?detail?.version:undefined" :dark="dark" @stock="openStock" @journal="navigate('trades',$event)"/><SectionPanel v-if="r" title="所选日报原始持仓快照" :data="r.portfolio_snapshot" :quality="r.data_quality.portfolio_snapshot" @stock="openStock"/></template>
        <template v-else-if="menu==='publications'">
          <div v-if="backfill" ref="fillPanel">
            <n-card class="panel" :title="'补报 · '+backfill.day+' '+sessionTitle(backfill.session)">
              <template #header-extra><n-button size="small" @click="backfill=undefined">取消补报</n-button></template>
              <p class="muted">请上传已核对的正式报告 JSON。预检不会入库。确认后按现有订阅推送，不能用测试件、其他时段或修订版补缺。</p>
              <ReportImport :key="backfill.day+backfill.session" :target="backfill" @saved="backfilled"/>
            </n-card>
          </div>
          <PublicationCenter ref="center" @review="reviewSlot" @open="openReport" @backfill="prepareBackfill"
            @notifications="systemTab='notify';navigate('system')" @calendar="openCalendar"
            @migration="navigate('test')" @monitor="navigate('monitor')"/>
          <ScheduledReports @changed="centerChanged"/>
        </template>
        <template v-else-if="menu==='monitor'">
          <DeploymentPanel :timezone="siteTimezone" :web="web" :server="server" :checking="probing" @refresh="checkVersion">
            <n-button size="small" @click="systemTab='notify';navigate('system')">查看 Server酱 订阅与投递状态</n-button>
            <n-button size="small" @click="navigate('publications')">自动发布中心</n-button>
            <n-button size="small" @click="navigate('governance')">数据治理</n-button>
            <n-button size="small" @click="systemTab='backup';navigate('system')">检查备份与恢复</n-button>
          </DeploymentPanel><MonitorPanel @calendar="openCalendar" @publications="navigate('publications')"/>
        </template>
        <template v-else-if="menu==='system'">
          <div class="system-tabs">
            <n-button size="small" :type="systemTab==='general'?'primary':'default'" @click="systemTab='general'">基础设置</n-button>
            <n-button size="small" :type="systemTab==='mcp'?'primary':'default'" @click="systemTab='mcp'">MCP 服务</n-button>
            <n-button size="small" :type="systemTab==='backup'?'primary':'default'" @click="systemTab='backup'">备份与恢复</n-button>
            <n-button size="small" :type="systemTab==='notify'?'primary':'default'" @click="systemTab='notify'">消息通知</n-button>
            <n-button size="small" :type="systemTab==='data'?'primary':'default'" @click="systemTab='data';loadSystem()">数据维护与投递记录</n-button>
          </div>
          <GeneralSettings v-if="systemTab==='general'" @site-updated="onSiteUpdated" @relogin="onForceRelogin"/>
          <McpSettings :timezone="siteTimezone" v-else-if="systemTab==='mcp'"/>
          <BackupPanel v-else-if="systemTab==='backup'" @changed="checkVersion"/>
          <NotificationSettings v-else-if="systemTab==='notify'"/>
          <template v-else>
            <MarketImport :initial-year="calendarTarget" @changed="marketChanged"/>
            <n-card title="导入与维护" class="panel"><p class="muted">先导入核实过的交易日历。日报 JSON 必须符合结构化协议；导入与 MCP 使用相同校验和版本控制。</p><div class="import-row"><label>交易日历 JSON <input type="file" accept=".json,application/json" :disabled="busy" @change="uploadCalendar"></label></div><ReportImport @saved="reportSaved"/><n-button size="small" @click="navigate('test')">测试归档与迁移</n-button> <n-button size="small" @click="loadSystem">刷新记录</n-button></n-card>
            <div class="history-tools">
              <label>投递时段 <select class="archive-date" v-model="logSession" @change="loadSystem"><option value="">全部时段</option><option v-for="s in sessions" :key="s.id" :value="s.id">{{s.title}}</option></select></label>
              <label>投递分区 <select class="archive-date" v-model="logTest" @change="loadSystem"><option value="">全部分区</option><option value="false">正式</option><option value="true">测试</option></select></label>
            </div>
            <SectionPanel title="最近投递记录" :data="logs"/>
            <n-card title="交易日历" class="panel"><div class="table-tools"><n-input v-model:value="year" size="small" placeholder="年份"/><n-button size="small" @click="loadCalendar">查询</n-button></div><SectionPanel title="已维护日期" :data="calendar"/></n-card>
          </template>
        </template>
        <template v-else-if="menu!=='history'&&menu!=='governance'"><template v-if="r"><SectionPanel v-for="key in pageSections[menu]||[]" :key="key" :title="sectionTitle(key)" :section="key" :archive="archiveLabel" :data="r[key]" :quality="r.data_quality[key]" @stock="openStock"/></template><n-card v-else class="panel"><div class="empty">暂无所选交易日的数据</div></n-card></template>
        <footer>FinanceDesk · 仅展示归档资料与数据提供方的核验声明，不代表实时行情或独立验证结果。</footer>
      </section>
      <div class="mobile-links" aria-label="常用页面">
        <button v-for="item in [{id:'home',label:'总览'},{id:'portfolio',label:'持仓'},{id:'stock',label:'研究'},{id:'verification',label:'验证'},{id:'history',label:'历史'}]" :key="item.id"
          :aria-current="menu===item.id?'page':undefined" @click="navigate(item.id)">{{item.label}}</button>
      </div>
    </main>
  </div>
</div>
</n-config-provider>
</template>
