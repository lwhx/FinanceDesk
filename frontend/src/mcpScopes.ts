import expectedTypes from './publicationTypes.json' with { type:'json' }
import expectedTools from './mcpContract.json' with { type:'json' }

export const mcpScopeOptions = [
  ['reports.write', '投递日报', '预检、归档和补更三个时段的日报'],
  ['reports.read', '查询日报', '报告正文、质量、归档状态、健康摘要和日历'],
  ['research.read', '查询研究', '个股研究、观察清单和观点验证'],
  ['trades.read', '查询交易', '有效交易的数量、价格和费用，不含备注'],
  ['portfolio.read', '读取持仓', '股票、数量、成本和快照版本'],
  ['market.read', '查询行情', '补充日线，配合查询研究可查看价格缺口'],
  ['market.sync', '补充行情', '写入核实的交易日历与未复权日线'],
  ['portfolio.sync', '同步持仓', '保存整份持仓快照，须先勾选读取持仓'],
]

export function scopeLabel(code:string) {
  if (code==='offline_access') return '自动续期'
  return mcpScopeOptions.find(([scope])=>scope===code)?.[1] ?? '其他权限'
}

const oauthErrors:Record<string,string> = {
  invalid_grant:'授权无效或已失效', invalid_scope:'权限范围无效', invalid_request:'请求参数无效',
  invalid_client:'客户端认证失败', invalid_target:'授权目标无效', unsupported_grant_type:'不支持此授权方式',
  invalid_redirect_uri:'回调地址无效', oauth_https_required:'授权需要 HTTPS', grant_not_found:'找不到授权',
}

export function oauthErrorLabel(code:string) {
  return Object.hasOwn(oauthErrors, code) ? oauthErrors[code] : '其他授权错误'
}

export interface McpTool { name:string; scopes:string[]; parameters:string[] }

// The catalog is authoritative for compound requirements. Never combine grants,
// use the defaults for a missing scope list, or treat an unknown tool as public.
export function compareGrant(tools:McpTool[], scopes?:string[]) {
  if (!tools.length || !scopes?.length || tools.some(tool=>!tool.scopes?.length)) return
  const granted = new Set(scopes)
  const matched:string[] = []
  const gaps = new Map<string, { missing:string[]; tools:string[] }>()
  for (const tool of tools) {
    const missing = tool.scopes.filter(s=>!granted.has(s)).sort()
    if (!missing.length) {
      matched.push(tool.name)
      continue
    }
    const key = missing.join(' ')
    const group = gaps.get(key) ?? { missing, tools:[] }
    group.tools.push(tool.name)
    gaps.set(key,group)
  }
  return { matched, gaps:[...gaps.values()] }
}

const sameNames = (a:string[], b:string[]) => a.length===b.length && b.every(name=>a.includes(name))
const names = (value:unknown) => Array.isArray(value) && value.every(v=>typeof v==='string' && !!v.trim())
export function validTools(tools:unknown):tools is McpTool[] {
  return Array.isArray(tools) && tools.every(t=>typeof t?.name==='string' && !!t.name &&
    names(t.scopes) && t.scopes.length && names(t.parameters))
}

// Compare the full service contract, independently of the current user's access.
export function catalogIssues(tools:unknown) {
  if(!validTools(tools))return ['工具目录结构不完整']
  const issues:string[]=[]
  const seen=new Set<string>()
  for (const tool of tools) {
    if(seen.has(tool.name))issues.push(tool.name+' 重复注册')
    seen.add(tool.name)
    const expected=expectedTools.find(t=>t.name===tool.name)
    if(!expected)issues.push(tool.name+' 不在本版目录中')
    else {
      if(!sameNames(tool.scopes,expected.scopes))issues.push(tool.name+' 权限不一致')
      if(!sameNames(tool.parameters,expected.parameters))issues.push(tool.name+' 参数不一致')
    }
  }
  for(const t of expectedTools)if(!seen.has(t.name))issues.push('缺少 '+t.name)
  return issues
}

// Only accept names. No schema, token, payload or persistent storage required.
export function compareParameters(parameters:string[], input:string) {
  const tokens=input.trim().split(/[，,、\s]+/).filter(Boolean)
  if(!tokens.length)return
  if(tokens.some(name=>!/^[a-z][a-z0-9_]{0,63}$/.test(name)))return {invalid:true} as const
  const supplied=new Set(tokens)
  return {invalid:false, missing:parameters.filter(name=>!supplied.has(name)),
    extra:[...supplied].filter(name=>!parameters.includes(name))} as const
}

export interface PublicationSchema {fields:string[]; report_types:string[]; test_flag:boolean; types?:Record<string,string>}

export const publicationFields=Object.keys(expectedTypes)
  .filter(path=>/^report\.[a-z_]+$/.test(path)).map(path=>path.slice(7))
const reportTypes=['daily_market','pre_market','intraday','post_market']

export function publicationIssues(schema?:PublicationSchema) {
  if (!schema || !names(schema.fields) || !names(schema.report_types))return ['缺少日报字段定义']
  const issues:string[]=[]
  if (!sameNames(schema.fields,publicationFields))issues.push('报告子字段不匹配')
  if (!sameNames(schema.report_types,reportTypes))issues.push('报告时段枚举不匹配')
  if (schema.test_flag!==true)issues.push('缺少布尔测试标记')
  const actual=schema.types
  if(!actual || typeof actual!=='object' || Array.isArray(actual))issues.push('缺少投递参数及嵌套类型定义')
  else {
    const mismatch=Object.entries(expectedTypes).filter(([path,type])=>actual[path]!==type).map(([path])=>path)
    if (mismatch.length)issues.push('类型、格式或必填标记不匹配 · '+mismatch.slice(0,6).join('、'))
    if (Object.keys(actual).some(k=>!Object.hasOwn(expectedTypes,k)))issues.push('存在本版未定义的字段')
  }
  return issues
}

export function validPublicationSchema(schema?:PublicationSchema):schema is PublicationSchema {
  return !publicationIssues(schema).length
}

export function comparePublication(schema:PublicationSchema|undefined, fields:string, types:string) {
  if (!validPublicationSchema(schema)) return
  const nested=compareParameters(schema.fields,fields)
  const sessions=compareParameters(schema.report_types,types)
  const legacyOnly=!!sessions && !sessions.invalid && !sessions.extra.length &&
    !sessions.missing.includes('daily_market') && sessions.missing.length===schema.report_types.length-1
  return {nested,sessions,legacyOnly,missingFlag:!!nested && !nested.invalid && nested.missing.includes('is_test')}
}


export function scopeDiff(current:string[], target:string[]) {
  const difference=(a:string[],b:string[])=>a.filter(s=>s!=='offline_access'&&!b.includes(s))
  return {added:difference(target,current),removed:difference(current,target)}
}

export function expiryHint(end:string|null|undefined, now=Date.now()) {
  if(!end)return '永不过期'
  const delta=Date.parse(end)-now
  if(!Number.isFinite(delta))return '有效期异常'
  if(delta<=0)return '已过期'
  if(delta<86400000)return '不足 1 天'
  return '剩余 '+Math.ceil(delta/86400000)+' 天'
}
