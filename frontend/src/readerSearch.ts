// Use offsets in the original UTF-16 text so even Unicode case folding keeps DOM boundaries.
export function occurrences(text:string,term:string){
  if(!term)return []
  const literal=term.replace(/[.*+?^$()|[\]{}\\]/g,'\\$&')
  return Array.from(text.matchAll(new RegExp(literal,'giu')),m=>[m.index!,m.index!+m[0].length] as const)
}
export function searchRanges(article:HTMLElement,term:string){
  const ranges:Range[]=[]
  const walker=document.createTreeWalker(article,NodeFilter.SHOW_TEXT)
  let group:Element|null=null, content=''
  let parts:{node:Node;offset:number}[]=[]
  function flush(){
    let i=0
    for(const [from,to] of occurrences(content,term)){
      while(parts[i+1]&&parts[i+1].offset<=from)i++
      const range=document.createRange()
      range.setStart(parts[i].node,from-parts[i].offset)
      while(parts[i+1]&&parts[i+1].offset<to)i++
      range.setEnd(parts[i].node,to-parts[i].offset)
      ranges.push(range)
    }
    content='';parts=[]
  }
  for(let node=walker.nextNode();node;node=walker.nextNode()){
    const block=node.parentElement?.closest('h1,h2,h3,h4,h5,h6,p,li,th,td,pre,.reader-summary,blockquote')
    if(!block||!article.contains(block)||!node.nodeValue)continue
    if(group!==block){flush();group=block}
    parts.push({node,offset:content.length})
    content+=node.nodeValue
  }
  flush()
  return ranges
}
