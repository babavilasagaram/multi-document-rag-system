import { useEffect, useRef, useState, type ReactNode } from 'react'
import { FileText, ThumbsUp, ThumbsDown, X } from 'lucide-react'
import { getErrorMessage, previewPage, saveFeedback } from '../api/client'
import type { DocumentRecord, SourceReference } from '../api/types'

function Dialog({title, children, close}: {title: string, children: ReactNode, close: () => void}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = ref.current!
    element.showModal()
    return () => element.close()
  }, [])
  return <dialog className="research-dialog" ref={ref} aria-label={title} onCancel={close}>
    <div className="research-title"><strong>{title}</strong>
      <button aria-label="Close dialog" onClick={close}><X size={19}/></button>
    </div>
    {children}
  </dialog>
}

export function ScopePicker({docs, ids, apply, close}: {
  docs: DocumentRecord[], ids: number[], apply: (value: number[]) => void, close: () => void
}) {
  const [picked, setPicked] = useState(ids)
  return <Dialog title="Search documents" close={close}>
    <p>Changing the selection starts a new chat. Leave all unchecked to search your library.</p>
    <div className="scope-list">
      {docs.map(d => <label key={d.document_id}>
        <input type="checkbox" checked={picked.includes(d.document_id)}
          onChange={e=>setPicked(e.target.checked ? [...picked,d.document_id] : picked.filter(id=>id!==d.document_id))}/>
        <span>{d.filename} <small>#{d.document_id} · v{d.version}</small></span>
      </label>)}
    </div>
    <div className="research-actions">
      <button onClick={()=>setPicked([])}>Clear selection</button>
      <button className="button primary" onClick={()=>apply(picked)}>
        {picked.length ? `Use selected (${picked.length})` : 'Use all documents'}
      </button>
    </div>
  </Dialog>
}

async function digest(bytes: ArrayBuffer) {
  const hash = await crypto.subtle.digest('SHA-256',bytes)
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('')
}

export function PagePreview({source, close}: {source: SourceReference, close: () => void}) {
  const [data,setData] = useState<Awaited<ReturnType<typeof previewPage>>>()
  const [error,setError] = useState('')
  const [file,setFile] = useState<File>()
  const [url,setUrl] = useState('')
  useEffect(()=>{
    let active = true
    previewPage(source).then(d=>{if(active) setData(d)}).catch(e=>{if(active) setError(getErrorMessage(e))})
    return ()=>{active=false}
  },[source])
  useEffect(()=>{
    if (!data || !file) return
    let active = true
    let objectUrl = ''
    async function verify(pdf: File, signature: string, expected: string) {
      if (pdf.size > 20*1024*1024) throw new Error('Choose an original PDF up to 20 MiB.')
      const raw = await digest(await pdf.arrayBuffer())
      const key = await digest(new TextEncoder().encode(raw + signature).buffer)
      if (key !== expected) throw new Error('This file could not be matched to the cited version.')
      if (active) {
        objectUrl = URL.createObjectURL(pdf.slice(0,pdf.size,'application/pdf'))
        setUrl(objectUrl + '#page=' + source.page)
      }
    }
    verify(file,data.signature,data.digest).catch(e=>{if(active) setError(getErrorMessage(e))})
    return ()=>{active=false; if(objectUrl) URL.revokeObjectURL(objectUrl)}
  },[data,file,source.page])
  return <Dialog title={source.filename} close={close}>
    <p>Document #{source.document_id} · Version {source.version} · Page {source.page}</p>
    {!data && !error && <p>Loading passages…</p>}
    {data && <>
      <p>Indexed passages may overlap. To view the original layout, choose the same PDF on this device. It stays in your browser.</p>
      <input aria-label="Choose original PDF" type="file" accept="application/pdf" onChange={e=>{
        setError(''); setUrl(''); setFile(e.target.files?.[0])
      }}/>
      {url && <><a href={url} target="_blank" rel="noopener noreferrer">Open verified PDF in a new tab</a>
        <iframe src={url} title="Verified PDF preview"/></>}
    </>}
    {error && <p role="alert">{error}</p>}
    {data?.passages.map((text,i)=><p className="page-excerpt" key={i}>{text}</p>)}
  </Dialog>
}

export function Feedback({id}: {id: string}) {
  const [vote,setVote] = useState<boolean>()
  const [saving,setSaving] = useState(false)
  const [error,setError] = useState('')
  async function rate(value: boolean) {
    setSaving(true)
    setError('')
    try { await saveFeedback(id,value); setVote(value) }
    catch(e) {setError(getErrorMessage(e))}
    finally {setSaving(false)}
  }
  return <div className="research-actions votes">
    <span role="status">{error || (saving?'Saving…':vote===undefined?'Helpful?':'Rating saved')}</span>
    {[true,false].map(v=><button key={String(v)} aria-label={v?'Helpful answer':'Unhelpful answer'}
      disabled={saving} aria-pressed={vote===v} onClick={()=>rate(v)}>
      {v?<ThumbsUp size={15}/>:<ThumbsDown size={15}/>}</button>)}
  </div>
}

export function Citations({sources, open}: {sources: SourceReference[], open: (source: SourceReference)=>void}) {
  return <div className="research-actions citations">
    {sources.map(s=><button key={`${s.document_id}-${s.version}-${s.page}`} onClick={()=>open(s)}>
      <FileText size={14}/>{s.filename} · #{s.document_id} · p. {s.page}
    </button>)}
  </div>
}
