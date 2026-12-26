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
