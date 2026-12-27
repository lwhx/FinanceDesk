import expected from './publishSchema.json' with { type:'json' }
import contract from './publicationTypes.json' with { type:'json' }
import { publicationFields } from './mcpScopes.ts'

type Node=Record<string,unknown>
function object(value:unknown):value is Node {
  return !!value && typeof value==='object' && !Array.isArray(value)
}

// Compare every constraint, including nested alternatives. Annotation order,
// documentation and JSON object key order have no effect on validation.
function fingerprint(value:unknown,key='',depth=0):string {
  if(depth>24) throw Error()
  if(Array.isArray(value)) {
    const children=value.map(v=>fingerprint(v,'',depth+1))
    if(['required','enum','anyOf','oneOf','allOf','type'].includes(key))children.sort()
    return '['+children.join(',')+']'
  }
  if(!object(value)) return JSON.stringify(value)
  const named=key==='properties'||key==='$defs'
  return '{'+Object.keys(value).sort().filter(k=>named||!['title','description','$comment','examples'].includes(k))
    .map(k=>JSON.stringify(k)+':'+fingerprint(value[k],k,depth+1)).join(',')+'}'
}
const expectedFingerprint=fingerprint(expected)

// Read the tool schema locally. Do not dereference URLs or echo arbitrary pasted values.
export function diagnoseSchema(input:string) {
  if (!input.trim()) return []
  try {
    if (input.length>131072) throw Error()
    let source:unknown=JSON.parse(input)
    if(object(source)&&object(source.result))source=source.result
    if(object(source)&&Array.isArray(source.tools))source=source.tools
    const unwrap=(item:unknown)=>object(item)&&object(item.function)?item.function:item
    if(Array.isArray(source)){
      const tools=source.map(unwrap).filter(t=>object(t)&&t.name==='publish_daily_report')
      if(!tools.length)return ['目录未列出 publish_daily_report，请检查连接权限和客户端缓存。']
      if(tools.length!==1)return ['发现重复投递定义，请单独核对各连接。']
      source=tools[0]
    }
    source=unwrap(source)
    if (!object(source)||('name' in source&&source.name!=='publish_daily_report')) throw Error()
    const root=source.inputSchema ?? source.parameters ?? source
    if (!object(root) || !object(root.properties) || !root.properties.report) throw Error()
    const paths=new Map<string,string>()
    const notes:string[]=[]
    let visited=0
    function visit(node:unknown,path:string,required=false,depth=0):void {
      if (!object(node) || !object(root) || depth>12 || ++visited>512) throw Error()
      if ('$ref' in node) {
        const name=typeof node.$ref==='string' && /^#\/\$defs\/(\w+)$/.exec(node.$ref)?.[1]
        if (!name || !object(root.$defs) || !Object.hasOwn(root.$defs,name)) throw Error()
        const target=root.$defs[name]
        if (name==='JsonValue' && object(target) && !Object.keys(target).length) {
          paths.set(path,'json')
          return
        }
        visit(target,path,required,depth+1)
        return
      }
      const kinds=(Array.isArray(node.anyOf)?node.anyOf:[node]).map(t=>object(t)?t.type:'?').sort().join('|')
      if (path) paths.set(path,kinds+(node.format?':'+node.format:'')+(required?'!':''))
      if (path==='report.report_type') {
        const values=node.enum
        if (!Array.isArray(values) || values.length!==4 ||
            !['daily_market','pre_market','intraday','post_market'].every(t=>values.includes(t)))
          notes.push('时段不完整，请刷新目录。旧式 daily_market 仅兼容盘后。')
      }
      if (path.startsWith('min_') && !path.includes('.') && (node.minimum!==0 || node.maximum!==100))
        notes.push('质量门槛应为 0 至 100 的整数。')
      if (object(node.properties)) {
        for (const [key,value] of Object.entries(node.properties)) {
          if (!/^[a-z][a-z0-9_]*$/.test(key)) throw Error()
          visit(value,path?path+'.'+key:key,Array.isArray(node.required)&&node.required.includes(key),depth+1)
        }
      }
      if (node.items) visit(node.items,path+'[]',false,depth+1)
      if (object(node.additionalProperties)) visit(node.additionalProperties,path+'.*',false,depth+1)
    }
    visit(root,'')
    if (!paths.has('dry_run') || !paths.has('report.is_test'))
      notes.unshift('检测到旧版或不完整的客户端目录。请暂停试投，刷新工具列表后再核对。')
    const missing=Object.keys(contract).filter(k=>!paths.has(k))
    const mismatch=Object.entries(contract).filter(([k,t])=>paths.has(k)&&paths.get(k)!==t).map(([k])=>k)
    if (missing.length) notes.push('缺少 '+missing.join('、'))
    if (mismatch.length) notes.push('类型、格式或必填标记不匹配 · '+mismatch.join('、'))
    if ([...paths.keys()].some(k=>!Object.hasOwn(contract,k))) notes.push('存在本版未声明的参数或字段。')
    if (publicationFields.some(k=>!paths.has('report.'+k))) notes.push('报告子字段不完整。')
    if (fingerprint(root)!==expectedFingerprint) {
      if (!object(root.properties.dry_run) || root.properties.dry_run.default!==false)
        notes.push('dry_run 默认值缺失或变化。预检必须明确传入布尔 true。')
      notes.push('完整约束不匹配，请核对默认值、必填项、时区、版本、枚举、长度和数值范围。目录结构变化也需人工确认。')
    }
    return [...new Set(notes)]
  } catch {
    return ['无法解析。请只粘贴 publish_daily_report 的 inputSchema JSON，引用须使用本地 $defs。']
  }
}

// An initialize result identifies server software, not the cached tool contract.
function handshakeCheck(raw:string,site:string){
  if(!raw.trim())return {label:'',mismatch:false}
  try{
    if(raw.length>32768)throw Error()
    const data=JSON.parse(raw)
    const {protocolVersion:p,serverInfo:s}=data?.result??data
    if(typeof p!=='string'||!/^\d{4}-\d\d-\d\d$/.test(p)||typeof s?.version!=='string'||
       !/^v?\d{1,5}\.\d{1,5}\.\d{1,5}$/.test(s.version))throw Error()
    const v=s.version.replace(/^v/,'')
    return {mismatch:v!==site,label:'MCP 协议 '+p+' · 握手版本 '+v+' · '+(v===site?'与站点版本一致，仍需核对工具定义':'与站点版本不同，请检查连接地址、桥接服务和缓存')}
  }catch{return {mismatch:true,label:'无法核对版本，请提供含 protocolVersion 和 serverInfo.version 的 initialize 结果。'}}
}

export function handshake(raw:string,site:string){
  return handshakeCheck(raw,site).label
}

// A single inputSchema carries no information about other tool grants.
export function catalogDiff(input:string,names:string[]){
  if(!input.trim()||input.length>131072)return ''
  try{
    let value:unknown=JSON.parse(input)
    if(object(value)&&object(value.result))value=value.result
    if(object(value))value=value.tools
    if(!Array.isArray(value))return ''
    const seen=new Set<string>()
    for(let t of value){
      if(object(t)&&object(t.function))t=t.function
      if(object(t)&&typeof t.name==='string'&&names.includes(t.name))seen.add(t.name)
    }
    const missing=names.filter(n=>!seen.has(n))
    return '目录匹配 '+seen.size+' / '+names.length+' 个，重复、未知或不在所选范围 '+(value.length-seen.size)+' 个。'+
      (missing.length?'缺少 '+missing.join('、')+'。请先核对授权范围。':'')
  }catch{return ''}
}

// Summarise only known capability gaps. An observed grant, a pasted schema and
// the server's own catalog are independent; none proves the other two.
export function clientUpgrade(input:string,fields:string,types:string,raw:string,site:string,init:string){
  const names=(s:string)=>new Set(s.trim().split(/[，,、\s]+/).filter(Boolean))
  const args=names(input),keys=names(fields),sessions=names(types)
  const notes:string[]=[]
  const issues=diagnoseSchema(raw)
  if(args.size===1&&args.has('report'))notes.push('客户端仅有 report，缺少预检开关、严格模式和五项质量目标。')
  else if(args.size){
    const missing=Object.keys(expected.properties).filter(k=>!args.has(k))
    if(missing.length)notes.push('顶层参数缺少 '+missing.join('、')+'。')
  }
  if(keys.size&&!keys.has('is_test'))notes.push('缺少 report.is_test，无法安全区分测试稿。')
  if(sessions.size===1&&sessions.has('daily_market'))notes.push('仅支持 daily_market，无法选择三个明确时段。')
  if(issues.length)notes.push(issues[0])
  if(handshakeCheck(init,site).mismatch)notes.push('未确认当前握手属于本站版本，请核对网关地址和独立桥接服务。')
  return {notes,issues,blocked:notes.length>0}
}
