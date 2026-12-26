// Keep imported data intact. The reader consumes just one body and its metadata.
const bodyKeys = ['report_markdown', 'content_markdown', 'analysis_markdown', 'body_markdown', 'markdown', 'report_md']
const legacyKeys = ['content', 'body', 'text', 'report', 'analysis']

export function articleFields(data: unknown, section?: string) {
  const ai = section === 'ai_analysis'
  if (ai && typeof data === 'string' && data.trim()) {
    return { source: data, used: new Set<string>() }
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) return
  const record = data as Record<string, unknown>
  const nonempty = (key: string) => typeof record[key] === 'string' && !!record[key].trim()
  const body = (ai ? [...bodyKeys, ...legacyKeys] : bodyKeys).find(nonempty)
  const summary = ['summary', 'abstract'].find(nonempty)
  if (!body && !(ai && summary)) return
  const title = ['report_title', 'title'].find(nonempty)
  const get = (key?: string) => key ? record[key] as string : ''
  const source = get(body || summary)
  return {
    source, title: get(title),
    summary: get(summary).trim() === source.trim() ? '' : get(summary),
    used: new Set([body, summary, title].filter((key): key is string => !!key))
  }
}

// Only explicit web destinations. Never request embedded images or resolve relative
// archive links against the local authenticated application.
export function webUrl(value: unknown): string | undefined {
  if (typeof value !== 'string' || !/^https?:\/\/[^/]/i.test(value) || /[\s\\\u0000-\u001f\u007f]/u.test(value)) return
  try {
    const url = new URL(value)
    if (!url.username && !url.password && url.hostname) return url.href
  } catch { /* invalid URL stays plain text */ }
}
