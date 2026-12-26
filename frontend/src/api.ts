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
async function request<T>(path:string,method:'GET'|'POST'|'PUT',body?:unknown):Promise<T>{
  const generation=sessionGeneration
  const init:RequestInit=method==='GET'
    ?{credentials:'same-origin',cache:'no-store'}
    :{method,credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-FinanceDesk':'1'},body:JSON.stringify(body)}
  const response=await fetch('/api/v1'+path,init)
  const json=await response.json().catch(()=>({detail:'服务返回异常'}))
  if(response.status===401&&generation===sessionGeneration&&!['/login','/session','/setup/status','/setup'].includes(path)){
    window.dispatchEvent(new Event('financedesk:unauthorized'))
  }
  if(!response.ok) throw new ApiError(response.status,typeof json.detail==='string'?json.detail:'请求失败')
  return json as T
}
export function api<T>(path:string,body?:unknown):Promise<T>{
  return request<T>(path,body===undefined?'GET':'POST',body)
}
export function apiPut<T>(path:string,body:unknown):Promise<T>{
  return request<T>(path,'PUT',body)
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
export interface ReportQuality {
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
