import { parseArchiveJson } from './archiveJson.ts'
import type { MarketSession } from './marketSessions'
export interface Quality {status:string; source_ids:string[]; note:string}
export interface Report {
  trade_date:string; generated_at:string; report_type:string;
  data_quality:Record<string,Quality>; data_sources:unknown[];
  [key:string]:unknown
}
export interface ReportEnvelope {report_type:MarketSession;quality:ReportQuality;is_test:boolean;version:number; latest_version:number; saved_at:string; history:{version:number;saved_at:string}[]; report:Report}
export interface ReportIndex {trade_date:string; report_type:MarketSession; latest_version:number}
export interface Stock {market:string;code:string;name:string;asset_type?:string}
export interface StockEntry {report_type:MarketSession;trade_date:string;section:string;version:number;quality:Quality;data:Record<string,unknown>}
export class ApiError extends Error {
  status:number
  detail:string
  constructor(status:number, detail:string){
    super(detail)
    this.status=status
    this.detail=detail
  }
}
let sessionGeneration=0
// Ignore a delayed unauthorized response from a previous login.
export function advanceApiSession(){sessionGeneration++}
async function request<T>(path:string,method:'GET'|'POST'|'PUT',body?:string,download=false):Promise<T>{
  const generation=sessionGeneration
  const init:RequestInit=method==='GET'
    ?{credentials:'same-origin',cache:'no-store'}
    :{method,credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-FinanceDesk':'1'},body}
  const response=await fetch('/api/v1'+path,init)
  if(response.ok && download) {
    if(!response.headers.get('content-disposition')?.startsWith('attachment;'))throw new Error('请核对服务版本后重新下载。')
    return await response.blob() as T
  }
  const archive=response.ok && method==='GET' && /^\/(reports|stocks|test-migrations)\//.test(path)
  const json=archive ? parseArchiveJson(await response.text()) : await response.json().catch(()=>({detail:'服务返回异常'}))
  if(response.status===401&&generation===sessionGeneration&&!['/login','/session','/setup/status','/setup'].includes(path)){
    window.dispatchEvent(new Event('financedesk:unauthorized'))
  }
  if(!response.ok) throw new ApiError(response.status,typeof json.detail==='string'?json.detail:'请求失败')
  return json as T
}
export function api<T>(path:string,body?:unknown):Promise<T>{
  return request<T>(path,body===undefined?'GET':'POST',JSON.stringify(body))
}
export function apiPut<T>(path:string,body:unknown):Promise<T>{
  return request<T>(path,'PUT',JSON.stringify(body))
}

type Coverage = { total: number; usable: number }
export function defaultTargets() {
  return {min_completeness:0, min_verified:0, min_indices:0, min_sectors:0, min_closes:0}
}
export type PublicationTargets = ReturnType<typeof defaultTargets>
export function validTargets(t:PublicationTargets) {
  return Object.values(t).every(value=>Number.isInteger(value) && value>=0 && value<=100)
}
type Metric = Coverage & {minimum:number; met:boolean; gaps:string[]}
export type TemplateVerdict={
  met:boolean;warnings:number;exclusions:number;empty:number;verified:number
  failed:('market_indices'|'sector_rankings'|'closes')[]
  zero_usable:('market_indices'|'sector_rankings'|'closes')[]
  evidence_missing?:number;inherited_rows?:number;thresholds_met?:boolean
}
export interface ReportQuality {
  acceptance?:TemplateVerdict
  targets?: {
    completeness:Metric; verified:Metric; met:boolean; verified_empty?:string[]
    rows?:Record<'market_indices'|'sector_rankings'|'closes',Coverage & {minimum:number; met:boolean; reason:string|null}>
  }
  session: MarketSession
  closing_archive:boolean
  modules: Record<string,string>
  counts: Record<string,number>
  statistics: {
    sector_rankings: Coverage
    market_indices: Coverage
    closes: Coverage
    turnover: boolean
    net_inflow: boolean
  }
  rows?: Partial<Record<'market_indices'|'sector_rankings', {usable_indices:number[];display_only_indices?:number[];alias_count:number;reasons:Record<string,number>}>>
  warnings: string[]
  preflight?: {
    rates_pct: Partial<Record<'market_indices'|'sector_rankings'|'closes',number|null>>
    row_checks?: Array<{section:string;field:string;reason:string;first_row:number;count:number;hint:string}>
    inherited_rows?:number
    evidence_missing?:number
    explicit_evidence?: Array<{section:string;field:string;first_row:number;count:number;row_numbers?:number[]}>
    zero_usable: string[]
    warning?: string
    guidance: Record<string,string>
  }
  exclusions?: Array<{section:string; reason:string; field:string; indices:number[]; count:number; hint?:string; missing_count?:number; missing_indices?:number[]}>
}
export interface Receipt {
  report_type: MarketSession
  trade_date: string
  success: boolean
  status: string
  projected_status: string | null
  is_test: boolean
  version: number | null
  error_code: string | null
  quality: ReportQuality
}

// Parse only to validate the envelope. Passing the original document through to
// Python avoids rounding integer IDs, changing 1.0 to 1 or rewriting exponents.
export function reportBody(raw:string,options?:Record<string,unknown>) {
  const value:unknown=JSON.parse(raw)
  if(!value || typeof value!=='object' || Array.isArray(value))throw new SyntaxError('需要完整的日报 JSON 对象')
  if(!options)return raw
  if(Object.hasOwn(options,'report'))throw new TypeError('重复的报告参数')
  const rest=JSON.stringify(options)
  return '{"report":'+raw+(rest==='{}'?'}':','+rest.slice(1))
}

export function sendReport<T>(path:string,raw:string,options?:Record<string,unknown>){
  return request<T>(path,'POST',reportBody(raw,options))
}

export async function downloadReport(key:{trade_date:string;version:number;report_type:MarketSession},draft=false,test=false) {
  const q=new URLSearchParams({version:String(key.version),report_type:key.report_type,draft:String(draft),test:String(test)})
  const blob=await request<Blob>('/reports/'+key.trade_date+'/export?'+q,'GET',undefined,true)
  const link=document.createElement('a')
  const url=URL.createObjectURL(blob)
  link.href=url
  link.download='financedesk-'+key.trade_date+'-'+key.report_type+'-v'+key.version+(draft?'-draft':test?'-test':'')+'.json'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
