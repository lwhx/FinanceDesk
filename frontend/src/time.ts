// Instant timestamps are Unix seconds or ISO strings with an explicit offset.
// A date-only or unzoned archive field must never acquire the browser's zone.
export const beijing = 'Asia/Shanghai'
const formatters = new Map<string, Intl.DateTimeFormat>()

function instant(value:number|string) {
  if (typeof value === 'number') return new Date(value * 1000)
  const match = /^(\d{4}-\d{2}-\d{2})[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/i.exec(value)
  if (!match) return
  const day = new Date(match[1] + 'T00:00:00Z')
  if (!Number.isFinite(day.valueOf()) || !day.toISOString().startsWith(match[1])) return
  return new Date(value.replace(' ','T'))
}

export function stamp(value:number|string|null|undefined, zone=beijing) {
  if (value == null || value === '') return '—'
  const date = instant(value)
  if (!date || !Number.isFinite(date.valueOf())) return typeof value === 'string' ? value : '—'
  const timeZone = zone || beijing
  let formatter = formatters.get(timeZone)
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('zh-CN', {
      timeZone, year:'numeric', month:'numeric', day:'numeric',
      hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
    })
    formatters.set(timeZone, formatter)
  }
  return formatter.format(date)
}

export function archiveStamp(value:string) {
  const rendered = stamp(value)
  return rendered === value || !value ? undefined : rendered + '（北京时间）'
}
