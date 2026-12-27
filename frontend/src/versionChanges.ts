import type { Report } from './api'

function equal(a:unknown,b:unknown):boolean {
  if(a===b)return true
  if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false
  const x=a as Record<string,unknown>,y=b as Record<string,unknown>
  return Object.keys(x).length===Object.keys(y).length && Object.keys(x).every(k=>Object.hasOwn(y,k)&&equal(x[k],y[k]))
}

export function changedFields(before:Report,after:Report){
  const sections=new Set([...Object.keys(before.data_quality),...Object.keys(after.data_quality),'data_sources'])
  return Array.from(sections).flatMap(section=>{
    const a=before[section],b=after[section]
    const fields=new Set<string>()
    const x=Array.isArray(a)?a:[a],y=Array.isArray(b)?b:[b]
    for(let i=0;i<Math.max(x.length,y.length);i++){
      const l=x[i],r=y[i]
      if(!l||!r){fields.add('行数变化');continue}
      for(const key of new Set([...Object.keys(l),...Object.keys(r)])){
        if(!equal(l[key],r[key]))fields.add(key)
      }
    }
    if(!equal(before.data_quality[section],after.data_quality[section]))fields.add('核实状态或来源说明')
    return fields.size?[{section,fields:[...fields]}]:[]
  })
}
