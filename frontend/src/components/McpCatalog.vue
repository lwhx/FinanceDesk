<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { NCard, NAlert, NButton } from 'naive-ui'
import { catalogDiff, clientUpgrade, handshake } from '../clientSchema'
import { stamp } from '../time'
import { sessionTitle } from '../marketSessions'
import { api } from '../api'
import { catalogIssues, publicationIssues, compareParameters, comparePublication, type PublicationSchema, validTools, scopeLabel, type McpTool } from '../mcpScopes'
type Preview={at:number;actor:string;strict:boolean;session:string;test:boolean;success:boolean;code?:string}
import PublishGuard from './PublishGuard.vue'
import ToolActivity from './ToolActivity.vue'
import {protocolHint,type Usage,type ToolEvent} from '../accessCheck'
type Catalog={protocol_history?:{at:string;actor:string;event:ToolEvent}[];reminders?:{monitor:boolean;subscribed:boolean};usage?:Record<string,Usage>;last_preview?:Preview;tools:McpTool[];version:string;publication_schema?:PublicationSchema}
const emit=defineEmits<{catalog:[tools:McpTool[]]}>()
const props=defineProps<{tokens:{id:number;name:string;status:string;expired?:boolean;scopes:string[]}[]}>()
const catalog=ref<Catalog>(), selection=ref(0), busy=ref(false), failed=ref(false)
const warnings=computed(()=>Object.entries(catalog.value?.usage??{}).flatMap(([actor,value])=>{
  const issue=value.protocol_warning
  if(!issue||(selection.value&&actor!=='bearer:'+selection.value))return []
  return [{id:actor.startsWith('oauth:')?'OAuth '+actor.slice(6,14):'Bearer #'+actor.slice(7),...issue}]
}).sort((a,b)=>b.time-a.time))
const last=computed(()=>catalog.value?.last_preview)
const active=computed(()=>props.tokens.filter(t=>t.status==='active'&&!t.expired))
const visible=computed(()=>{
  const allowed=active.value.find(t=>t.id===selection.value)?.scopes??[]
  return catalog.value?.tools.filter(t=>!selection.value||t.scopes.every(x=>allowed.includes(x)))??[]
})
const publish=computed(()=>visible.value.find(t=>t.name==='publish_daily_report'))
const initResult=ref('')
const clientSchema=ref('')
const clientList=computed(()=>catalogDiff(clientSchema.value,visible.value.map(t=>t.name)))

const input=ref(''), fields=ref(''), types=ref('')
const schema=computed(()=>catalog.value?.publication_schema)
const upgrade=computed(()=>clientUpgrade(input.value,fields.value,types.value,clientSchema.value,catalog.value?.version??'',initResult.value))
const clientIssues=computed(()=>upgrade.value.issues)
const comparison=computed(()=>comparePublication(schema.value, fields.value, types.value))
const comparisons=computed(()=>[
  {name:'report 子字段',diff:comparison.value?.nested},
  {name:'report.report_type 可选值',diff:comparison.value?.sessions},
])
function clearInput() { initResult.value=clientSchema.value=input.value=fields.value=types.value='' }
const issues=computed(()=>[...catalogIssues(catalog.value?.tools),...publicationIssues(schema.value)])
const differences=computed(()=>publish.value && compareParameters(publish.value.parameters,input.value))
const nameMismatch=computed(()=>[differences.value,...comparisons.value.map(d=>d.diff)]
  .some(d=>d&&(d.invalid||d.missing.length||d.extra.length)))
const blocked=computed(()=>!!(nameMismatch.value||upgrade.value.blocked||issues.value.length))
async function load(){
  busy.value=true;failed.value=false
  try{
    const data=await api<Catalog>('/settings/mcp/catalog')
    if(!validTools(data?.tools))throw new Error()
    catalog.value=data
  }
  catch{failed.value=true;catalog.value=undefined}
  finally{busy.value=false;emit('catalog',catalog.value?.tools??[])}
}
watch(selection,clearInput)
watch(active,items=>{if(selection.value&&!items.some(t=>t.id===selection.value))selection.value=0})
onMounted(load)
</script>
<template>
  <n-card id="contract-review" title="MCP 工具与权限核对" class="panel">
    <p v-if="last">本进程最近一次 MCP 预检 · {{stamp(last.at)}} · {{last.actor}} · {{sessionTitle(last.session)}} · {{last.test?'测试':'正式稿'}} · {{last.strict?'严格':'普通'}} · {{last.success?'通过':'未通过 '+(last.code||'')}}</p>
    <p v-else-if="catalog">本进程暂未收到可核对的 MCP 预检。重启后清空，目录匹配不表示客户端已执行预检。</p>
    <div class="table-tools">
      <label>本机工具目录 <select v-model.number="selection">
        <option :value="0">全部注册工具</option>
        <option v-for="t in active" :key="t.id" :value="t.id">令牌 {{t.name}} · #{{t.id}}</option>
      </select></label>
      <span v-if="catalog">v{{catalog.version}} · 匹配 {{visible.length}} / {{catalog.tools.length}} 个</span>
      <n-button size="small" @click="load" :loading="busy">重读服务端目录</n-button>
    </div>
    <n-alert v-if="failed" type="error">无法读取服务端目录，请确认前后端版本一致。</n-alert>
    <template v-if="catalog">
      <n-alert v-if="warnings.length" type="warning" title="检测到疑似旧版投递协议">
        <p v-for="w in warnings.slice(0,5)" :key="w.id">
          {{w.id}} · {{stamp(w.first)}} 起累计 {{w.count}} 次缺参，最近 {{stamp(w.time)}} · {{w.missing.join('、')}}
        </p>
        <p>涉及 {{warnings.length}} 个历史连接，可能包含已停用的授权。请按连接核对工具定义并刷新目录，完成严格预检。缺参提示跨重启保留，直到同一连接以完整协议严格投递并新增正式版本。勿为清除提示而试投。</p>
      </n-alert>
      <details>
        <summary>投递协议历史 · 最近 {{catalog.protocol_history?.length??0}} 次提交请求</summary>
        <p>只记录请求参数是否齐全和结果，不保存原文或密钥。预检单独在内存核对。客户端软件版本与站点版本各自独立，目录差异请用下方工具定义核对。</p>
        <p v-for="row in catalog.protocol_history" :key="row.at">{{stamp(row.at)}} · {{row.actor}} · 站点 {{row.event.server}} · {{row.event.ok?'成功':'失败'}} · {{protocolHint({publication:row.event})}}</p>
      </details>
      <p v-if="catalog?.reminders">凭据到期提醒 · {{catalog.reminders.monitor?'已开启 30、7、1 天检查':'检查未开启，请核对 MCP 和监控规则'}} · {{catalog.reminders.subscribed?'已订阅外发事件，实际送达需核对通道':'未启用外发或未订阅此事件'}}</p>
      <details>
        <summary>Bearer 实际调用与协议检查</summary>
        <p class="muted">仅记录升级后的调用。目录读取和预检仅在当前进程保留，重启后显示最近持久化的调用。缺少参数只能说明本次未传入。</p>
        <div v-for="t in tokens.filter(t=>!selection||t.id===selection)" :key="t.id">
          <strong>{{t.name}} #{{t.id}}</strong><ToolActivity :usage="catalog?.usage?.['bearer:'+t.id]"/>
        </div>
      </details>
      <p>全部注册工具显示本站目录总数。可在此筛选独立 Bearer 令牌，或<a href="#oauth-tools">核对各项 OAuth 实际授权</a>。</p>
      <n-alert v-if="issues.length" type="warning">本站目录与本版不符，请检查运行版本。{{issues.join('、')}}</n-alert>
      <p v-if="!publish">当前选择不含日报投递权限，请核对所选令牌。</p>
      <p v-else-if="!issues.length">已核对 {{schema?.fields.length}} 个报告子字段、嵌套类型和必填标记。投递接口支持 dry_run 与 require_clean。先用 dry_run=true 预检，查看质量提示。严格模式遇到警告或排除项将阻止归档。min_completeness、min_verified 分别设置最低完整度与核实率，min_indices、min_sectors、min_closes 分别设置指数、板块、收盘价最低逐行可用率（整数百分比，0 关闭），预检和提交时须带上相同参数。</p>
      <p class="muted">此处只检查本站已注册工具与权限，无法读取客户端缓存。若客户端缺少参数，请刷新工具列表。若缺少工具，请对照实际授权范围，调整 OAuth 权限后需重新授权。</p>
      <n-alert v-if="publish" :type="blocked?'warning':'info'" :show-icon="false">
        <strong>投递协议综合诊断</strong>
        <p v-if="blocked" role="alert">暂停客户端归档与试投，保留聊天交付。先核对以下差异。</p>
        <p v-for="note in upgrade.notes" :key="note">{{note}}</p>
        <p>站点目录{{issues.length?'待核对':'正常'}} · {{selection?'选中令牌可投递':'请单独核对授权'}} · 客户端定义{{nameMismatch?'已填写的参数名有差异':!clientSchema.trim()?'待提供':clientIssues.length?'存在差异':'与本站一致'}}</p>
        <details><summary>核对 MCP 握手版本与客户端缓存</summary>
          <label>粘贴脱敏的 initialize 结果（仅本地解析，请勿粘贴密钥或请求头）
            <textarea v-model="initResult" rows="2" maxlength="32768" autocomplete="off" spellcheck="false"/>
          </label>
          <p role="status">{{handshake(initResult,catalog.version)||'待提供握手信息'}} · 站点 {{catalog.version}}</p>
          <p>{{!clientSchema.trim()?'请继续对比下方投递参数':blocked?'协议存在差异，请刷新工具后再核对':'参数匹配，可进行只读预检'}}</p>
        </details>
        <p v-if="selection">{{protocolHint(catalog?.usage?.['bearer:'+selection])}}</p>
        <details :open="blocked">
          <summary>ChatGPT 连接升级向导</summary>
          <ol>
            <li>仅有一个工具时，先<a href="#oauth-tools">对照实际授权</a>。只选投递权限时返回一个工具符合预期。需要新增权限时保留原连接，在 ChatGPT 重新授权。自动续期不会扩权。</li>
            <li>核对连接域名和 /mcp 路径，刷新客户端工具列表。若仍只有 report 参数或 daily_market 时段，请核对桥接版本，重新连接后再比较参数。重读本站目录不会清除客户端缓存。</li>
            <li>在下方粘贴脱敏的工具定义或逐项核对名称。确认全部参数后，用同一授权按模板严格预检，显式填写 dry_run=true 和 is_test，不得通过正式提交测试。</li>
            <li>等待下一次获授权的正常投递，核对回执和入库质量，再考虑开启正式投递保护。此向导不修改授权或任务。</li>
          </ol>
        </details>
      </n-alert>
      <details v-if="publish">
        <summary>对比客户端 publish_daily_report 投递参数</summary>
        <p>可粘贴客户端工具定义核对完整结构，也可在下方逐项核对名称。所有对比只在当前页面运行。请勿粘贴密钥、令牌或报告内容。</p>
        <label>客户端 inputSchema JSON
          <textarea v-model="clientSchema" rows="4" maxlength="131072" autocomplete="off" spellcheck="false" placeholder="粘贴 publish_daily_report 的 inputSchema、单个工具定义或 tools/list 结果" />
        </label>
        <p v-if="clientList">{{selection?'按选中令牌权限':'按本站完整目录，授权子集可能更少'}} · {{clientList}}</p>
        <n-alert v-if="clientSchema.trim()" :type="clientIssues.length?'warning':'success'" :show-icon="false">
          <p v-for="issue in clientIssues" :key="issue">{{issue}}</p>
          <span v-if="!clientIssues.length">与本版 8 个顶层参数、24 个报告子字段、嵌套类型、四种时段、默认值及约束一致。请另行确认客户端已授权投递。</span>
        </n-alert>
        <p>本站参数 · <code>{{publish.parameters.join('、')}}</code></p>
        <label>只粘贴客户端列出的顶层参数名，以逗号、顿号或空格分隔。不要输入令牌或报告。仅在此页面比较，不上传、不保存。
          <textarea v-model="input" maxlength="1024" rows="2" autocomplete="off" spellcheck="false" placeholder="例如 report, dry_run" />
        </label>
        <p v-if="blocked" role="status">检测到协议差异，勿直接试投。<a href="#contract-review">查看升级步骤</a></p>
        <p v-if="differences?.invalid">格式无法识别，请只填写参数名。</p>
        <template v-else-if="differences">
          <p v-if="differences.missing.length">客户端缺少 {{differences.missing.join('、')}}。可能仍使用旧版目录。先核对服务地址并刷新工具列表，缺少预检参数时请先在网页预检，勿直接正式试投。</p>
          <p v-if="differences.extra.length">本站未声明 {{differences.extra.join('、')}}。请核对版本和客户端参数层级。</p>
          <p v-if="!differences.missing.length&&!differences.extra.length">顶层参数名与本站一致。还需核对子字段、时段、测试标记和投递权限。</p>
        </template>
        <template v-if="comparison && schema">
          <p>本站 report 子字段 · <code>{{schema.fields.join('、')}}</code></p>
          <label>客户端 report 子字段名（含测试标记）
            <textarea v-model="fields" maxlength="2048" rows="2" autocomplete="off" spellcheck="false" placeholder="例如 report_type, trade_date, is_test" />
          </label>
          <p>本站 report.report_type 可选值 · <code>{{schema.report_types.join('、')}}</code></p>
          <label>客户端 report.report_type 可选值
            <textarea v-model="types" maxlength="512" rows="2" autocomplete="off" spellcheck="false" placeholder="例如 daily_market, pre_market, intraday, post_market" />
          </label>
          <p v-if="comparison.missingFlag" class="warning">客户端缺少 report.is_test，禁止投递测试稿，以免写入正式归档。</p>
          <p v-if="comparison.legacyOnly" class="warning">客户端仅支持旧式 daily_market，不能指定三时段。请刷新工具列表，勿用旧类型替代指定时段。</p>
          <template v-for="{name,diff} in comparisons" :key="name">
            <p v-if="!diff">{{name}}未核对。</p>
            <p v-else-if="diff.invalid">{{name}}格式无法识别，请只填写名称。</p>
            <p v-else>{{name}} ·
              <span v-if="diff.missing.length">客户端缺少 {{diff.missing.join('、')}}。</span>
              <span v-if="diff.extra.length">本站未声明 {{diff.extra.join('、')}}。</span>
              <span v-if="!diff.missing.length&&!diff.extra.length">名称一致。</span>
            </p>
          </template>
          <p class="muted">手动输入区只比对填入的名称。请另行确认 report.is_test 支持布尔值。扩大 OAuth 权限不能更新客户端缓存的参数。</p>
        </template>
        <p v-else>本站投递参数或报告结构不完整，请核对前后端版本，暂停投递。</p>
        <n-button v-if="input||fields||types||clientSchema||initResult" size="tiny" @click="clearInput">清空</n-button>
      </details>
      <details><summary>查看工具、必要权限及参数</summary>
        <div class="table-scroll"><table><thead><tr><th>工具</th><th>需要全部权限</th><th>顶层参数</th></tr></thead>
        <tbody><tr v-for="t in visible" :key="t.name"><td>{{t.name}}</td>
          <td>{{t.scopes.map(s=>scopeLabel(s)+' ('+s+')').join('、')}}</td>
          <td>{{t.parameters.join('、')||'无'}}</td></tr></tbody></table></div>
      </details>
    </template>
    <PublishGuard />
  </n-card>
</template>
<style scoped>
label,select{max-width:100%}select{background:var(--bg);color:inherit;padding:5px;border:1px solid var(--border);border-radius:5px}
textarea{display:block;width:100%;box-sizing:border-box;color:inherit;background:var(--bg);border:1px solid var(--border)}
summary{cursor:pointer;margin:6px 0}p{overflow-wrap:anywhere}td{max-width:340px;white-space:normal;overflow-wrap:anywhere}
</style>
