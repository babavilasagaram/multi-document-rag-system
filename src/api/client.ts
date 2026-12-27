import type {
  DocumentsResponse,
  DocumentRecord,
  HealthResponse,
  QueryResponse,
  SourceReference,
  UploadProgress,
  UploadResponse,
} from './types'

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

let session: { token: string; end: () => void } | undefined

export function setSession(value?: typeof session) {
  session = value
}

export const getSignInConfig = () => request<{ client_id: string }>('/auth/config')
export const verifyAccount = (token: string) =>
  request<{ sub: string; email: string | null; expires: number; workspace_controls?: boolean }>('/auth/me', {
    headers: { Authorization: `Bearer ${token}` },
  })

export class ApiError extends Error {
  constructor(
    message: string,
    public status?: number,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

function safeMessage(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== 'object') return fallback
  const data = payload as Record<string, unknown>
  if (typeof data.detail === 'string') return data.detail
  if (typeof data.message === 'string') return data.message
  if (Array.isArray(data.detail)) {
    const first = data.detail[0]
    if (first && typeof first === 'object' && typeof (first as Record<string, unknown>).msg === 'string') {
      return (first as Record<string, string>).msg
    }
  }
  return fallback
}

async function fetchResponse(path: string, init?: RequestInit) {
  let response: Response
  try {
    const active = session
    const headers = new Headers(init?.headers)
    if (active) headers.set('Authorization', `Bearer ${active.token}`)
    response = await fetch(`${API_BASE_URL}${path}`, { ...init, headers, redirect: 'error' })
    if (response.status === 401 && active && active === session) active.end()
  } catch {
    throw new ApiError(navigator.onLine ? 'Service unavailable. Check your connection and try again.' : 'You are offline. Reconnect to continue.')
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    throw new ApiError(safeMessage(payload, `The request failed with status ${response.status}.`), response.status)
  }
  return response
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetchResponse(path, init)
  const payload = await response.json().catch(() => null)
  return payload as T
}

export function previewPage(source: SourceReference) {
  return request<{passages: string[], digest: string, signature: string}>(
    `/documents/${source.document_id}/versions/${source.version}/pages/${source.page}`)
}

export function saveFeedback(id: string, helpful: boolean) {
  return request(`/query/${id}/feedback`, {
    method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({helpful}),
  })
}

export type ResearchAnswer = QueryResponse & {answer_id: string}

export async function research(question: string, ids: number[], previous: string | undefined,
                               progress: (text: string) => void, signal: AbortSignal): Promise<ResearchAnswer> {
  const response = await fetchResponse('/query/stream', {
    method:'POST', signal, headers:{'Content-Type':'application/json'},
    body: JSON.stringify({question, previous, document_ids: ids.length ? ids : null}),
  })
  if (!response.body) throw new ApiError('No response stream.')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    while (true) {
      const {value,done} = await reader.read()
      if (done) throw new ApiError('Answer interrupted. Please retry.')
      pending += value
      const lines = pending.split('\n')
      pending = lines.pop()!
      for (const line of lines) {
        if (!line.trim()) continue
        const item = JSON.parse(line)
        if (item.type === 'error') throw new ApiError(item.text)
        if (item.type === 'status' || item.type === 'draft') progress(item.text)
        if (item.type === 'final' && typeof item.answer === 'string' && Array.isArray(item.sources)
            && typeof item.answer_id === 'string') return item
      }
    }
  } catch (error) {
    if (error instanceof ApiError) throw error
    throw new ApiError('Answer interrupted. No final answer was saved.')
  } finally {
    await reader.cancel().catch(() => {})
  }
}

export function getHealth() {
  return request<HealthResponse>('/health')
}

export async function getDocuments(): Promise<DocumentsResponse> {
  const payload = await request<unknown>('/documents')
  if (!payload || typeof payload !== 'object' || !Array.isArray((payload as DocumentsResponse).documents)) {
    throw new ApiError('The backend returned an unexpected document response.')
  }
  const data = payload as DocumentsResponse
  return {
    documents: data.documents.filter(
      (document) =>
        document &&
        typeof document.filename === 'string' &&
        typeof document.chunks === 'number',
    ),
    total: typeof data.total === 'number' ? data.total : data.documents.length,
  }
}

export const getTrash = () => request<DocumentsResponse>('/documents?trash=true')

export const setTrashed = (record: DocumentRecord, trashed: boolean) =>
  request<{ trashed: boolean }>(
    `/documents/${record.document_id}/trash?expected_version=${record.version}&trashed=${trashed}`,
    { method: 'PUT' },
  )

export const setWorkspaceClosed = (closed: boolean) =>
  request<{ closed: boolean }>('/auth/workspace', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ closed }),
  })

export function getVersions(id: number) {
  return request<DocumentRecord[]>(`/documents/${id}/versions`)
}

export class MissingUpload extends ApiError {
  constructor(public job: string, message: string) {
    super(message, 409)
  }
}

type Stage = (text: string) => void

export async function resumeIndex(stage: Stage) {
  const active = session
  const result = await request<{job_id: string | null}>('/documents/jobs/resume', {
    method: 'POST', signal: AbortSignal.timeout(30_000),
  })
  return result.job_id ? waitForIndex(result.job_id, active, stage) : null
}

async function waitForIndex(job: string, active: typeof session, stage?: Stage): Promise<UploadResponse> {
  stage?.('Waiting for indexing')
  if (!/^[a-f0-9]{32}$/.test(job)) throw new ApiError('Invalid indexing job.')
  const deadline = Date.now() + 10 * 60_000
  let delay = 1000
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, delay))
    if (active !== session) throw new ApiError('Session changed. Refresh your library after signing in.')
    const status = await request<{
      state: string; result?: UploadResponse; code?: number; detail?: string; reupload?: boolean
    }>(`/documents/jobs/${job}`, { cache: 'no-store', signal: AbortSignal.timeout(30_000) })
    if (status.state === 'complete' && status.result) return status.result
    if (status.reupload) throw new MissingUpload(job, status.detail || 'Choose the same PDF to retry.')
    if (status.state === 'failed') throw new ApiError(status.detail || 'Indexing failed.', status.code)
    if (status.state === 'processing') stage?.('Indexing your document')
    delay = Math.min(5000, delay + 1000)
  }
  throw new ApiError('Indexing may still be running. Refresh your library before retrying.')
}

export function uploadDocument(
  file: File,
  onProgress?: (progress: UploadProgress) => void,
  target?: DocumentRecord,
  stage?: Stage,
  retryJob?: string,
): Promise<UploadResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const formData = new FormData()
    formData.append('file', file)

    const path = retryJob ? `/documents/jobs/${retryJob}/retry` : target
      ? `/documents/${target.document_id}/versions?expected_version=${target.version}`
      : '/documents/upload'
    xhr.open('POST', `${API_BASE_URL}${path}`)
    xhr.setRequestHeader('Prefer', 'respond-async')
    const active = session
    if (active) xhr.setRequestHeader('Authorization', `Bearer ${active.token}`)
    xhr.responseType = 'json'
    xhr.upload.addEventListener('progress', (event) => {
      if (!event.lengthComputable) return
      onProgress?.({
        loaded: event.loaded,
        total: event.total,
        percent: Math.round((event.loaded / event.total) * 100),
      })
    })
    xhr.addEventListener('load', () => {
      if (xhr.status === 401 && active && active === session) active.end()
      const payload = xhr.response
      if (xhr.status === 202) {
        resolve(waitForIndex(payload?.job_id, active, stage))
        return
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve((payload || {}) as UploadResponse)
        return
      }
      reject(new ApiError(safeMessage(payload, `Upload failed with status ${xhr.status}.`), xhr.status))
    })
    xhr.addEventListener('error', () => {
      reject(new ApiError('The upload could not reach the backend. Check the API connection and CORS settings.'))
    })
    xhr.timeout = 180_000
    xhr.addEventListener('timeout', () => reject(new ApiError('Upload timed out. Check pending indexing before uploading again.')))
    xhr.send(formData)
  })
}

export async function askQuestion(question: string): Promise<QueryResponse> {
  const payload = await request<unknown>('/query', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  })
  if (!payload || typeof payload !== 'object') {
    throw new ApiError('The backend returned an unexpected query response.')
  }
  const data = payload as Record<string, unknown>
  if (typeof data.answer !== 'string') {
    throw new ApiError('The query completed without a readable answer.')
  }
  const sources = Array.isArray(data.sources)
    ? data.sources.filter(
        (source): source is SourceReference =>
          !!source &&
          typeof source === 'object' &&
          typeof (source as SourceReference).filename === 'string',
      )
    : []
  return {
    question: typeof data.question === 'string' ? data.question : question,
    answer: data.answer,
    sources,
  }
}

export function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something unexpected happened. Please try again.'
}
