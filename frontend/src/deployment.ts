export interface Build {version:string; revision?:string|null}
export interface BackupSummary {
  enabled:boolean; configured:boolean; last_success:number|null; age_days:number|null
  stale_after_days:number; stale:boolean
}
export interface Runtime extends Build {
  static?: Build|null
  market_revision?: string
  pending_tests?: {days:number; versions:number; first:string|null}
  backup?: BackupSummary
  acceptance?: {checked_at:number;schema_expected:string;schema_current:boolean;
                active_by_kind:Record<string,number>;open_tasks:number|null}
}

export function shortCommit(sha?:string|null) {
  return sha?.match(/^[0-9a-f]{40}$/) ? sha.slice(0,9) : '未标记'
}

export function diagnosis(web:Build, server:Runtime|null) {
  if(!server?.version) return '服务版本读取失败。请检查容器及代理的 /api/ 转发。'
  if(server.version!==web.version) return '网页与服务版本不一致。请保存编辑内容，刷新后核对容器与首页缓存。'
  if(server.static && server.static.version!==server.version) return '容器内网页文件与服务版本不一致，请检查镜像和静态目录挂载。'
  const commits=[web.revision, server.revision, server.static?.revision].filter(Boolean)
  if(new Set(commits).size>1) return '相同版本存在不同构建提交，请检查缓存或负载均衡后面的各个实例。'
  if(!server.static) return '未读取到网页构建信息，请核对静态文件与服务部署。'
  if(commits.length!==3) return '版本一致，缺少构建提交号，无法核实是否为同一构建。'
  return ''
}

export function backupReminder(b?:BackupSummary) {
  if(!b)return ''
  const warnings:string[]=[]
  if(!b.enabled) warnings.push('WebDAV 自动备份未启用')
  else if(!b.configured) warnings.push('WebDAV 自动备份配置无效')
  if(b.last_success===null) warnings.push('暂无已验证的远端备份记录')
  else if(b.age_days!==null && b.age_days<0) warnings.push('最近备份时间晚于服务时间，请检查时钟')
  else if(b.stale) warnings.push('已 '+b.age_days+' 天没有成功的远端备份')
  return warnings.join('，')
}
