import { useEffect, useRef, useState } from 'react'
import { getErrorMessage, getSignInConfig, verifyAccount } from '../api/client'
import { Brand } from './Brand'

type Account = Awaited<ReturnType<typeof verifyAccount>>
declare global {
  interface Window {
    google?: { accounts: { id: {
      initialize(options: { client_id: string; callback: (response: { credential: string }) => void }): void
      renderButton(target: HTMLElement, options: object): void
    } } }
  }
}

async function loadGoogle() {
  if (window.google?.accounts.id) return
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.onload = () => resolve()
    script.onerror = () => reject(new Error('Google sign-in could not load. Check your connection.'))
    document.head.appendChild(script)
  })
}

export function SignIn({ onSuccess }: { onSuccess: (token: string, account: Account) => void }) {
  const button = useRef<HTMLDivElement>(null)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('Loading sign-in…')
  useEffect(() => {
    let disposed = false
    let pending = false
    async function start() {
      const { client_id } = await getSignInConfig()
      if (disposed) return
      await loadGoogle()
      if (disposed || !button.current) return
      const google = window.google?.accounts.id
      if (!google) throw new Error('Google sign-in is unavailable.')
      google.initialize({ client_id, callback: async ({ credential }) => {
        if (disposed || pending) return
        pending = true
        setError('')
        setStatus('Verifying your account…')
        try {
          const user = await verifyAccount(credential)
          if (!disposed) onSuccess(credential, user)
        } catch (err) {
          if (!disposed) setError(getErrorMessage(err))
        } finally {
          pending = false
          if (!disposed) setStatus('')
        }
      } })
      google.renderButton(button.current, { theme: 'outline', size: 'large', shape: 'pill' })
      setStatus('')
    }
    start().catch(err => {
      if (!disposed) { setStatus(''); setError(getErrorMessage(err)) }
    })
    return () => { disposed = true }
  }, [onSuccess])
  return <main className="signin">
    <section>
      <Brand />
      <h1>Open your workspace</h1>
      <p>Sign in to search your documents and review their version history.</p>
      <div ref={button} />
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error} <button onClick={() => window.location.reload()}>Retry</button></p>}
    </section>
  </main>
}
