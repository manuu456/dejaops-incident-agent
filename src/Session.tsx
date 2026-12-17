import { type FormEvent, useEffect, useState } from 'react'
import { api, ApiError, type Account } from './api'

export function Session({ children }: { children: (account: Account, signOut: () => Promise<void>) => React.ReactNode }) {
  const [account, setAccount] = useState<Account | null>()
  const [checkingError, setCheckingError] = useState('')
  const [check, setCheck] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    api.me(controller.signal).then(setAccount).catch((failure: unknown) => {
      if (controller.signal.aborted) return
      if (failure instanceof ApiError && failure.status === 401) setAccount(null)
      else setCheckingError('The workspace is unavailable. Try again in a moment.')
    })
    function expire() {
      setError('Your session expired. Sign in to continue.')
      setAccount(null)
    }
    window.addEventListener('dejaops:session-expired', expire)
    return () => {
      controller.abort()
      window.removeEventListener('dejaops:session-expired', expire)
    }
  }, [check])

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      setAccount(await api.login(String(form.get('email')), String(form.get('password'))))
    } catch (failure) {
      const message = failure instanceof ApiError ? failure.message : 'Unable to reach the workspace. Try again.'
      setError(message)
    } finally {
      setBusy(false)
    }
  }

  async function signOut() {
    await api.logout()
    setError('')
    setAccount(null)
  }

  if (account) return children(account, signOut)

  return <main className="session-page">
    <div className="session-panel">
      <div className="brand"><div className="brand-mark"><i /></div><span>DéjàOps</span></div>
      {checkingError ? <>
        <h1>Workspace unavailable</h1>
        <p role="alert">{checkingError}</p>
        <button className="primary" onClick={() => { setCheckingError(''); setCheck((value) => value + 1) }}>Try again</button>
      </> : account === undefined ? <p role="status">Checking session…</p> : <>
        <h1>Sign in to DéjàOps</h1>
        <form className="modal-form session-form" onSubmit={signIn}>
          <label>Email<input name="email" type="email" autoComplete="username" required /></label>
          <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
          {error && <p className="session-error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        </form>
      </>}
    </div>
  </main>
}
