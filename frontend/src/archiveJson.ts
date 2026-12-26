// Only JSON integer tokens outside strings can become bigint. Use numeric
// indices rather than sentinels so arbitrary report text and keys are safe.
// The host JSON parser still owns syntax, escapes, objects and duplicate keys.
const token = /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g
export function parseArchiveJson(source:string) {
  if (!/\d{16}/.test(source)) return JSON.parse(source)
  // Validate before indexing so a malformed integer cannot become a valid index.
  JSON.parse(source)
  const values:(number|bigint)[]=[]
  const indexed=source.replace(token, literal=>{
    if (literal[0]==='"') return literal
    const n=Number(literal)
    const exact=!Number.isSafeInteger(n) && /^-?\d+$/.test(literal)
    if (exact && literal.length>4301) throw new RangeError('整数超出归档范围')
    values.push(exact?BigInt(literal):n)
    return String(values.length-1)
  })
  return JSON.parse(indexed,(_,v)=>typeof v==='number'?values[v]:v)
}

// JSON.stringify cannot serialize bigint on its own. Restore unquoted
// numbers in the formatted view without touching digits in quoted strings.
export function archiveJson(value:unknown, indent?:number):string {
  const values:string[]=[]
  const indexed=JSON.stringify(value,(_,v)=>{
    if (typeof v!=='bigint' && typeof v!=='number') return v
    if (typeof v==='number' && !Number.isFinite(v)) return null
    values.push(String(v))
    return values.length-1
  },indent)
  return indexed.replace(token,t=>t[0]==='"'?t:values[Number(t)])
}

// Vue's default object interpolation cannot serialize nested bigints.
export function conflictValue(value:unknown) {
  return value!==null && typeof value==='object' ? archiveJson(value) : String(value)
}
