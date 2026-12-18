import { type FormEvent, useEffect, useRef, useState } from 'react'
import './App.css'
import { api, type Account, type Activity, type ApiIncident, type Diagnosis, type DiagnosisTriage, type IncidentStatusFilter, type IncidentSummary } from './api'
import { Session } from './Session'

type View = 'overview' | 'incidents' | 'history'
const PAGE_SIZE = 50

function Icon({ name }: { name: string }) {
  const icons: Record<string, React.ReactNode> = {
    grid: <><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
    pulse: <path d="M3 12h4l2-5 4 10 2-5h6"/>,
    clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
    search: <><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></>,
    close: <><path d="m6 6 12 12"/><path d="m18 6-12 12"/></>,
  }
  return <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{icons[name]}</svg>
}

function ageOf(createdAt: string) {
  const timestamp = /(?:Z|[+-]\d\d:\d\d)$/i.test(createdAt) ? createdAt : `${createdAt}Z`
  const minutes = Math.max(1, Math.floor((Date.now() - new Date(timestamp).getTime()) / 60000))
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h`
  return `${Math.floor(hours / 24)}d`
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = dialogRef.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  return (
    <dialog ref={dialogRef} className="modal" aria-labelledby="modal-title" onCancel={(event) => {
      event.preventDefault()
      onClose()
    }}>
      <header><h2 id="modal-title">{title}</h2><button type="button" className="icon-button" aria-label="Close dialog" onClick={onClose}><Icon name="close"/></button></header>
      {children}
    </dialog>
  )
}

function Pagination({ offset, count, total, hasNext, disabled, onPage }: {
  offset: number; count: number; total?: number; hasNext: boolean; disabled: boolean
  onPage: (offset: number) => void
}) {
  return <nav aria-label="Incident pages" className="pagination">
    <button type="button" disabled={disabled || offset === 0} onClick={() => onPage(Math.max(0, offset - PAGE_SIZE))}>Previous</button>
    <span role="status">{count ? `${offset + 1}–${offset + count}` : '0 results'}{total !== undefined ? ` of ${total}` : ''}</span>
    <button type="button" disabled={disabled || !hasNext} onClick={() => onPage(offset + PAGE_SIZE)}>Next</button>
  </nav>
}

function causeLabel(cause: string) {
  return cause.replaceAll('_', ' ').replace(/\bdb\b/i, 'DB').replace(/\bredis\b/i, 'Redis')
}

function TriagePanel({ triage }: { triage: DiagnosisTriage }) {
  const { shortlist, next_check: nextCheck, follow_up_check: followUp } = triage

  return <section className="triage-panel" aria-labelledby="triage-shortlist">
    <h3 id="triage-shortlist">Unconfirmed cause shortlist</h3>
    <ol className="triage-shortlist">
      {shortlist.map(({ cause }) => <li key={cause}>{causeLabel(cause)}</li>)}
    </ol>
    <div className="triage-check">
      <p className="triage-kicker">Suggested read-only check</p>
      <h4>{nextCheck.title}</h4>
      <p>{nextCheck.instructions}</p>
      {nextCheck.distinguishes.length > 0 && <dl className="triage-signals" aria-label="Signals to look for">
        {nextCheck.distinguishes.map(({ cause, signal }) => <div key={cause}>
          <dt>{causeLabel(cause)}</dt>
          <dd>{signal}</dd>
        </div>)}
      </dl>}
    </div>
    {followUp && followUp.distinguishes.length > 0 && <details className="triage-check">
      <summary>Second round if every first-round cause is weakened</summary>
      <h4>{followUp.title}</h4>
      <p>{followUp.instructions}</p>
      <dl className="triage-signals" aria-label="Second-round signals to look for">
        {followUp.distinguishes.map(({ cause, signal }) => <div key={cause}>
          <dt>{causeLabel(cause)}</dt>
          <dd>{signal}</dd>
        </div>)}
      </dl>
    </details>}
  </section>
}

export default function App() {
  return <Session>{(account, signOut) => <Workspace key={account.id} account={account} signOut={signOut}/>}</Session>
}

function Workspace({ account, signOut }: { account: Account; signOut: () => Promise<void> }) {
  const canOperate = account.role !== 'viewer'
  const [view, setView] = useState<View>('overview')
  const [incidents, setIncidents] = useState<ApiIncident[]>([])
  const [selected, setSelected] = useState<ApiIncident | null>(null)
  const selectedId = selected?.display_id ?? ''
  const [summary, setSummary] = useState<IncidentSummary | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [offset, setOffset] = useState(0)
  const [statusFilter, setStatusFilter] = useState<IncidentStatusFilter | ''>('')
  const [memoryEnabled, setMemoryEnabled] = useState(true)
  const [query, setQuery] = useState('')
  const [feedback, setFeedback] = useState('')
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null)
  const [activity, setActivity] = useState<Activity[]>([])
  const [apiError, setApiError] = useState('')
  const [loading, setLoading] = useState(false)
  const [loadingSaved, setLoadingSaved] = useState(false)
  const [loadingIncidents, setLoadingIncidents] = useState(true)
  const [listError, setListError] = useState('')
  const [listRetry, setListRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  const [showNew, setShowNew] = useState(false)
  const [showResolve, setShowResolve] = useState(false)
  const [formError, setFormError] = useState('')
  const [newIncident, setNewIncident] = useState({ title: '', service: '', environment: '', symptoms: '', logs: '' })
  const [outcome, setOutcome] = useState({
    cause: '', action: '', result: 'worked' as 'worked' | 'failed', notes: '',
    mode: 'manual' as 'manual' | 'recommendation', reason: '',
  })
  const analysisRequest = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    // Search changes debounce independently of list navigation. Cancelling the
    // previous timer/request keeps an older search from replacing current rows.
    const timer = window.setTimeout(() => {
      Promise.all([
        api.listIncidents({
          limit: view === 'overview' ? 8 : PAGE_SIZE + 1,
          offset: view === 'overview' ? 0 : offset,
          status: view === 'history' ? 'resolved' : view === 'incidents' ? statusFilter || undefined : undefined,
          q: view === 'incidents' ? query : undefined,
        }, controller.signal),
        api.incidentSummary(controller.signal),
      ]).then(([rows, counts]) => {
        if (controller.signal.aborted) return
        const page = view === 'overview' ? rows : rows.slice(0, PAGE_SIZE)
        setHasMore(view !== 'overview' && rows.length > PAGE_SIZE)
        setIncidents(page)
        setSummary(counts)
        if (view === 'incidents') {
          setSelected((current) => page.find((row) => row.display_id === current?.display_id) ?? current ?? page[0] ?? null)
        }
        setLoadingIncidents(false)
      }).catch((error: Error) => {
        if (controller.signal.aborted) return
        setListError(error.message)
        setLoadingIncidents(false)
      })
    }, view === 'incidents' && query ? 250 : 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [view, query, statusFilter, offset, listRetry])
  useEffect(() => () => analysisRequest.current?.abort(), [])
  useEffect(() => {
    if (!selectedId || view !== 'incidents') return
    const controller = new AbortController()
    setLoadingSaved(true)
    setActivity([])
    api.activity(selectedId, controller.signal).then((entries) => {
      if (!controller.signal.aborted) setActivity(entries)
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setApiError(error.message)
    })
    Promise.all([
      api.getIncident(selectedId, controller.signal),
      api.getDiagnosis(selectedId, controller.signal),
    ]).then(([row, saved]) => {
      if (controller.signal.aborted) return
      setSelected(row)
      setDiagnosis(saved)
      if (saved) setMemoryEnabled(saved.memory.enabled)
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setApiError(error.message)
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingSaved(false)
    })
    return () => controller.abort()
  }, [selectedId, view])

  function resetAnalysis() {
    analysisRequest.current?.abort()
    setDiagnosis(null)
    setLoading(false)
    setFeedback('')
    setApiError('')
  }

  function refreshList() {
    setListError('')
    setLoadingIncidents(true)
    setListRetry((value) => value + 1)
  }

  function navigate(nextView: View) {
    if (view === nextView) return
    resetAnalysis()
    setSelected(null)
    setOffset(0)
    setQuery('')
    setStatusFilter('')
    setListError('')
    setLoadingIncidents(true)
    setView(nextView)
  }

  function showIncident(row: ApiIncident) {
    if (row.display_id !== selectedId || view !== 'incidents') resetAnalysis()
    setSelected(row)
    if (view !== 'incidents') {
      setOffset(0)
      setQuery('')
      setStatusFilter('')
      setLoadingIncidents(true)
      setListError('')
      setView('incidents')
    }
  }

  function changeSearch(nextQuery: string) {
    resetAnalysis()
    setSelected(null)
    setQuery(nextQuery)
    setOffset(0)
    setView('incidents')
    setLoadingIncidents(true)
    setListError('')
  }

  function changeStatus(nextStatus: IncidentStatusFilter | '') {
    resetAnalysis()
    setSelected(null)
    setStatusFilter(nextStatus)
    setOffset(0)
    setLoadingIncidents(true)
    setListError('')
  }

  function changePage(nextOffset: number) {
    resetAnalysis()
    setSelected(null)
    setOffset(nextOffset)
    setLoadingIncidents(true)
    setListError('')
  }

  async function runDiagnosis() {
    if (!selectedId || !canOperate) return
    resetAnalysis()
    const controller = new AbortController()
    analysisRequest.current = controller
    setLoading(true)
    try {
      const result = await api.diagnose(selectedId, memoryEnabled, controller.signal)
      if (controller.signal.aborted) return
      setDiagnosis(result)
      setIncidents((rows) => rows.map((row) => row.display_id === selectedId && row.status === 'open'
        ? { ...row, status: 'investigating' }
        : row))
      setSelected((row) => row?.display_id === selectedId && row.status === 'open'
        ? { ...row, status: 'investigating' } : row)
      refreshList()
    } catch (error) {
      if (!controller.signal.aborted) setApiError((error as Error).message)
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }

  const memoryLabel = diagnosis?.memory.message ?? (memoryEnabled ? 'Memory enabled' : 'Memory is off')
  const currentTotal = query.trim() && view === 'incidents' ? undefined : view === 'history' ? summary?.resolved
    : statusFilter ? summary?.[statusFilter] : summary?.total
  const hasNext = hasMore && offset < 1_000_000
  const selectedOutsidePage = selected && !incidents.some((row) => row.display_id === selected.display_id)
  const hypothesisOutput = diagnosis?.steps.find((step) => step.step === 'hypothesize')?.output
  const rankingSource = hypothesisOutput && typeof hypothesisOutput === 'object' && 'source' in hypothesisOutput
    ? hypothesisOutput.source : undefined
  const rankingLabel = rankingSource === 'groq' ? 'Groq model ranking'
    : rankingSource === 'ollama' ? 'Ollama model ranking'
    : rankingSource === 'openai_compatible' ? 'OpenAI-compatible model ranking'
    : rankingSource === 'saved_fallback' ? 'Fallback hypothesis ranking'
    : 'Rule-based hypothesis ranking'

  const submitNewIncident = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setFormError('')
    try {
      const row = await api.createIncident(newIncident)
      setOffset(0)
      setQuery('')
      setStatusFilter('')
      showIncident(row)
      refreshList()
      setShowNew(false)
      setNewIncident({ title: '', service: '', environment: '', symptoms: '', logs: '' })
      setFeedback('Incident created.')
    } catch (error) {
      setFormError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const decide = async (decision: 'accepted' | 'rejected') => {
    if (!selected || !diagnosis) return
    setBusy(true)
    setApiError('')
    try {
      await api.decision(selected.display_id, {
        decision,
        recommendation: diagnosis.recommendation.action,
        cause: diagnosis.recommendation.cause,
        recommendation_id: diagnosis.recommendation_id,
      })
      setDiagnosis({ ...diagnosis, decision })
      setActivity(await api.activity(selected.display_id))
      setFeedback(decision === 'accepted'
        ? 'Recommendation approved. Apply it manually, then record the observed outcome.'
        : 'Recommendation rejected. No production change was made.')
    } catch (error) {
      setApiError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const openResolution = () => {
    const approved = diagnosis?.decision === 'accepted'
    setOutcome({
      cause: approved ? diagnosis.recommendation.cause : '',
      action: approved ? diagnosis.recommendation.action : '',
      result: 'worked',
      notes: '',
      mode: approved ? 'recommendation' : 'manual',
      reason: '',
    })
    setFormError('')
    setShowResolve(true)
  }

  const submitOutcome = async (event: FormEvent) => {
    event.preventDefault()
    if (!selected) return
    setBusy(true)
    setFormError('')
    try {
      const { mode, reason, ...observed } = outcome
      const payload = mode === 'manual'
        ? { ...observed, mode, reason }
        : { ...observed, mode: 'approved' as const, recommendation_id: diagnosis?.recommendation_id }
      const result = await api.resolve(selected.display_id, payload)
      setFeedback(result.memory_message ?? 'Outcome recorded.')
      setShowResolve(false)
      setSelected((row) => row?.display_id === selected.display_id
        ? { ...row, status: result.status, cause: result.status === 'resolved' ? outcome.cause : row.cause } : row)
      refreshList()
      const [updated, updatedDiagnosis, updatedActivity] = await Promise.all([
        api.getIncident(selected.display_id),
        api.getDiagnosis(selected.display_id, new AbortController().signal),
        api.activity(selected.display_id),
      ])
      setSelected(updated)
      setDiagnosis(updatedDiagnosis)
      setActivity(updatedActivity)
    } catch (error) {
      setFormError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function leaveWorkspace() {
    setBusy(true)
    try {
      await signOut()
    } catch (error) {
      setApiError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#workspace-main">Skip to workspace</a>
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><i /></div><span>DéjàOps</span></div>
        <nav aria-label="Primary navigation">
          <button className={view === 'overview' ? 'active' : ''} aria-label="Overview" aria-current={view === 'overview' ? 'page' : undefined} disabled={busy} onClick={() => navigate('overview')}><Icon name="grid"/><span>Overview</span></button>
          <button className={view === 'incidents' ? 'active' : ''} aria-label="Incidents" aria-current={view === 'incidents' ? 'page' : undefined} disabled={busy} onClick={() => navigate('incidents')}><Icon name="pulse"/><span>Incidents</span>{summary && <b>{summary.open + summary.investigating}</b>}</button>
          <button className={view === 'history' ? 'active' : ''} aria-label="Resolved incidents" aria-current={view === 'history' ? 'page' : undefined} disabled={busy} onClick={() => navigate('history')}><Icon name="clock"/><span>Resolved incidents</span></button>
        </nav>
        <div className="sidebar-bottom">
          <div className="profile"><div className="avatar" aria-hidden="true">{account.email.slice(0, 2).toUpperCase()}</div><div><strong title={account.email}>{account.email}</strong><small>{account.role}</small></div></div>
        </div>
      </aside>

      <main id="workspace-main">
        <header className="topbar">
          <label className="search-box"><span className="sr-only">Search incidents</span><Icon name="search"/><input value={query} disabled={busy} maxLength={200} onChange={(event) => changeSearch(event.target.value)} placeholder="Search incidents and services"/></label>
          <div className="top-actions">
            {canOperate && <button className="primary" aria-label="New incident" disabled={busy} onClick={() => { setFormError(''); setShowNew(true) }}><b aria-hidden="true">+</b> New incident</button>}
            <button className="resolve-button" disabled={busy} onClick={() => void leaveWorkspace()}>Sign out</button>
          </div>
        </header>
        {apiError && <div className="api-error" role="alert">{apiError}<button onClick={() => setApiError('')}>Dismiss</button></div>}

        {listError ? <div className="workspace-summary">
          <h1>Couldn’t load incidents</h1>
          <p role="alert">{listError}</p>
          <button className="primary" onClick={refreshList}>Try again</button>
        </div> : loadingIncidents ? <div className="empty-detail" role="status">Loading incidents…</div> : view !== 'incidents' ? (
          <section className="workspace-summary" aria-labelledby="summary-heading">
            <h1 id="summary-heading">{view === 'overview' ? 'Overview' : 'Resolved incidents'}</h1>
            {view === 'overview' && <dl className="incident-metrics">
              <div><dt>Open</dt><dd>{summary?.open ?? '—'}</dd></div>
              <div><dt>Investigating</dt><dd>{summary?.investigating ?? '—'}</dd></div>
              <div><dt>Resolved</dt><dd>{summary?.resolved ?? '—'}</dd></div>
            </dl>}
            {view === 'overview' && <h2>Recent incidents</h2>}
            <ul className="summary-incidents">
              {incidents.map((item) => (
                <li key={item.id}>
                  <button className="incident-card" disabled={busy} onClick={() => showIncident(item)}>
                    <strong>{item.title}</strong>
                    <span>{item.display_id} · {item.service} · {item.status}</span>
                    {view === 'history' && item.cause && <span>{item.cause.replaceAll('_', ' ')}</span>}
                  </button>
                </li>
              ))}
            </ul>
            {incidents.length === 0 && <p>{offset ? 'No incidents on this page.' : view === 'overview' ? 'No incidents yet.' : 'No resolved incidents yet.'}</p>}
            {view === 'history' && <Pagination offset={offset} count={incidents.length} total={currentTotal} hasNext={hasNext} disabled={busy} onPage={changePage}/>}
          </section>
        ) : <div className="workspace">
          <section className="incident-list" aria-label="Incident queue">
            <div className="list-heading"><div><p>OPERATIONS</p><h1>Incidents</h1></div>
              <select aria-label="Filter incidents by status" className="list-filter" value={statusFilter} disabled={busy}
                onChange={(event) => changeStatus(event.target.value as IncidentStatusFilter | '')}>
                <option value="">All</option><option value="open">Open</option><option value="investigating">Investigating</option><option value="resolved">Resolved</option>
              </select>
            </div>
            {selectedOutsidePage && <div className="selected-outside-page" role="status">Showing {selected?.display_id} from another page.</div>}
            <div className="incident-cards">
              {incidents.map((item) => (
                <button key={item.id} className={`incident-card ${selectedId === item.display_id ? 'selected' : ''}`} disabled={busy} aria-pressed={selectedId === item.display_id} onClick={() => showIncident(item)}>
                  <div className="incident-card-top"><span>{ageOf(item.created_at)} ago</span></div>
                  <h3>{item.title}</h3><p>{item.display_id} · {item.service}</p>
                  <div className="card-status"><i className={item.status === 'resolved' ? 'resolved' : ''}/>{item.status.replace('_', ' ')}</div>
                </button>
              ))}
              {!incidents.length && <div className="empty-state">{offset ? 'No incidents on this page.' : query || statusFilter ? 'No incidents match these filters.' : 'No incidents yet.'}</div>}
            </div>
            <Pagination offset={offset} count={incidents.length} total={currentTotal} hasNext={hasNext} disabled={busy} onPage={changePage}/>
          </section>

          <section className="detail-panel" id="incident-analysis">
            {selected ? <>
              <div className="detail-header">
                <div><div className="detail-id">{selected.display_id} · {selected.status}</div><h2>{selected.title}</h2><p>{selected.service} · {selected.environment} · created {ageOf(selected.created_at)} ago</p></div>
                {canOperate && selected.status !== 'resolved' && <button className="resolve-button" disabled={busy || loading || loadingSaved} onClick={openResolution}>
                  {diagnosis?.decision === 'accepted' ? 'Record outcome' : 'Record manual outcome'}
                </button>}
              </div>
              <div className="incident-context">
                <p>{selected.symptoms}</p>
                {selected.cause && <p>Recorded cause: {selected.cause.replaceAll('_', ' ')}</p>}
              </div>

              <div className="analysis-grid" aria-busy={loading || loadingSaved}>
                <article className="ai-analysis">
                  <div className="analysis-heading">
                    <div className="ai-name"><div className="ai-mark">D</div><div><strong>DéjàOps analysis</strong><small><i className={diagnosis?.memory.source === 'disabled' ? 'offline' : ''}/> {memoryLabel}</small></div></div>
                    {canOperate && selected.status !== 'resolved' && <label className="toggle"><span className="toggle-label">Memory</span><input type="checkbox" checked={memoryEnabled} disabled={busy || loadingSaved} onChange={(event) => { resetAnalysis(); setMemoryEnabled(event.target.checked) }} aria-label="Use incident memory"/><span/></label>}
                  </div>

                  {canOperate && selected.status !== 'resolved' && <button className="primary diagnose-button" disabled={busy || loading || loadingSaved} onClick={() => void runDiagnosis()}>{loading ? 'Running diagnosis…' : diagnosis ? 'Run again' : 'Run diagnosis'}</button>}
                  {loading || loadingSaved ? <div className="loading-state" role="status"><span/><h3>{loadingSaved ? 'Loading saved diagnosis' : 'Running diagnosis'}</h3></div> : diagnosis ? <>
                    <div className="agent-summary"><span>{diagnosis.tool_calls_used}/{6} tool calls</span><b>{diagnosis.recommendation.status.replaceAll('_', ' ')}</b></div>
                    <div className="agent-timeline">
                      {diagnosis.steps.map((step, index) => (
                        <div className="agent-step" key={`${step.step}-${index}`}><span>{index + 1}</span><div><small>{step.step}</small><strong title={step.tool}>{step.tool}</strong></div></div>
                      ))}
                    </div>
                    {diagnosis.recommendation.memory_requires_reverification && <div className="reverify" role="status"><strong>Memory crossed a major deploy.</strong><span>{diagnosis.recommendation.memory_reverified ? 'The current read-only check re-verified it.' : 'Re-verification is required before use.'}</span></div>}
                    {diagnosis.triage ? <TriagePanel triage={diagnosis.triage}/> : <>
                      <div className="confidence-row"><span>Hypothesis ranking score (unvalidated)</span><strong>{diagnosis.hypotheses[0]?.confidence ?? 0}/100</strong></div>
                      <p className="ranking-source">{rankingLabel}</p>
                      <div className="confidence-bar"><span style={{ width: `${diagnosis.hypotheses[0]?.confidence ?? 0}%` }}/></div>
                      <div className="cause"><span>?</span><div><small>LEADING ROOT CAUSE</small><h3>{causeLabel(diagnosis.recommendation.cause)}</h3></div></div>
                    </>}
                    <p className="analysis-copy">{diagnosis.check.source === 'simulation' ? 'Simulated check' : diagnosis.check.source === 'azure_monitor' ? 'Azure Monitor check' : 'Telemetry unavailable'} <strong>{diagnosis.check.name}</strong> · <strong>{diagnosis.check.result}</strong></p>
                    {diagnosis.check.source === 'azure_monitor' && <div className="changes">
                      <strong>Verified metric evidence</strong>
                      <span>{diagnosis.check.metric_namespace} / {diagnosis.check.metric_name}</span>
                      <span>Observed {diagnosis.check.observed_at}</span>
                      <span>{diagnosis.check.resource_id}</span>
                    </div>}
                    {(!diagnosis.triage || diagnosis.check.source !== 'unavailable') && <div className="evidence"><span>Evidence</span>{diagnosis.recommendation.evidence.map((item) => <span className="evidence-chip" key={item}>{item}</span>)}</div>}
                    {(!diagnosis.triage || diagnosis.recommendation.needs_approval || diagnosis.decision) && <div className="recommendation">
                      <div>RECOMMENDED NEXT ACTION</div><h3>{diagnosis.recommendation.action}</h3>
                      <p>Historical record: {diagnosis.recommendation.record.worked} worked · {diagnosis.recommendation.record.failed} failed</p>
                      {!!diagnosis.recommendation.avoid.length && <p className="avoid"><strong>Avoid:</strong> {diagnosis.recommendation.avoid.join(', ')}</p>}
                      {!!diagnosis.recommendation.needs.length && <p className="avoid"><strong>Still needed:</strong> {diagnosis.recommendation.needs.join(', ')}</p>}
                      {diagnosis.decision && <p className="decision-state">Decision: {diagnosis.decision}</p>}
                      {canOperate && selected.status !== 'resolved' && !diagnosis.decision && diagnosis.recommendation.needs_approval && <div className="approval-actions">
                        <button disabled={busy} onClick={() => void decide('rejected')}>Reject</button>
                        <button disabled={busy} onClick={() => void decide('accepted')}>{busy ? 'Saving…' : 'Approve'}</button>
                      </div>}
                    </div>}
                    {!!diagnosis.recommendation.recent_changes.length && <div className="changes"><strong>Recent change</strong><span>{diagnosis.recommendation.recent_changes[0].description}</span></div>}
                  </> : <p className="analysis-copy">No saved diagnosis.</p>}
                  {feedback && <div className="feedback" role="status">{feedback}</div>}
                  <details className="activity-history">
                    <summary>Decision and outcome history ({activity.length})</summary>
                    {activity.length === 0 ? <p>No recorded decisions or outcomes.</p> : <ol>
                      {activity.map((entry) => <li key={entry.id}>
                        <strong>{entry.event === 'approve' ? `Recommendation ${entry.decision}` : `${entry.mode ?? 'Recorded'} outcome: ${entry.result}`}</strong>
                        <span>{entry.actor} · {ageOf(entry.created_at)} ago</span>
                        {entry.action && <p>{entry.action}</p>}
                        {entry.reason && <p>{entry.reason}</p>}
                      </li>)}
                    </ol>}
                  </details>
                </article>

                <aside className="memory-panel" aria-label="Recalled experience">
                  <div className="memory-heading"><div><small>EXPERIENCE MEMORY</small><h3>Learned context</h3></div><span>{diagnosis?.memories.length ?? 0} matches</span></div>
                  <p className="memory-source">{memoryLabel}</p>
                  <div className="memory-cards">
                    {(diagnosis?.memories ?? []).slice(0, 5).map((memory, index) => (
                      <article key={String(memory.id ?? index)}><div><span>{String(memory.source ?? 'memory').replace('_', ' ')}</span></div><h4>{String(memory.id ?? 'Related incident')}</h4><p>{String(memory.content ?? 'Related incident memory')}</p><small>Evidence, not an instruction</small></article>
                    ))}
                    {!loading && !diagnosis?.memories.length && <article><div><span>NO RECALL</span></div><h4>No related memory</h4><p>The agent is using only current read-only evidence and general guidance.</p><small>No past fix was copied</small></article>}
                  </div>
                </aside>
              </div>
            </> : <div className="empty-detail">Select an incident to see its details.</div>}
          </section>
        </div>}
      </main>

      {showNew && <Modal title="Create incident" onClose={() => { if (!busy) setShowNew(false) }}>
        <form className="modal-form" onSubmit={submitNewIncident}>
          <label>Title<input required minLength={3} value={newIncident.title} onChange={(event) => setNewIncident({ ...newIncident, title: event.target.value })}/></label>
          <div className="form-row"><label>Service<input required minLength={2} value={newIncident.service} onChange={(event) => setNewIncident({ ...newIncident, service: event.target.value })}/></label><label>Environment<input required value={newIncident.environment} onChange={(event) => setNewIncident({ ...newIncident, environment: event.target.value })}/></label></div>
          <label>Symptoms<textarea required minLength={3} rows={3} value={newIncident.symptoms} onChange={(event) => setNewIncident({ ...newIncident, symptoms: event.target.value })}/><small>Describe observable behavior, not a guessed fix.</small></label>
          <label>Logs<textarea rows={4} maxLength={100000} value={newIncident.logs} onChange={(event) => setNewIncident({ ...newIncident, logs: event.target.value })}/><small>Common secrets and personal identifiers are masked. Submit only approved operational data.</small></label>
          {formError && <p className="session-error" role="alert">{formError}</p>}
          <div className="modal-actions"><button type="button" disabled={busy} onClick={() => setShowNew(false)}>Cancel</button><button className="primary" disabled={busy}>{busy ? 'Creating…' : 'Create incident'}</button></div>
        </form>
      </Modal>}

      {showResolve && <Modal title="Record observed outcome" onClose={() => { if (!busy) setShowResolve(false) }}>
        <form className="modal-form" onSubmit={submitOutcome}>
          {diagnosis?.decision === 'accepted' && <label>Outcome type<select value={outcome.mode} onChange={(event) => {
            const mode = event.target.value as 'manual' | 'recommendation'
            setOutcome({ ...outcome, mode, cause: diagnosis.recommendation.cause, action: diagnosis.recommendation.action })
          }}><option value="recommendation">Approved recommendation</option><option value="manual">Different action, manually recorded</option></select></label>}
          <label>Confirmed cause<input required maxLength={128} readOnly={outcome.mode === 'recommendation'} value={outcome.cause} onChange={(event) => setOutcome({ ...outcome, cause: event.target.value })}/></label>
          <label>Action taken<textarea required maxLength={256} readOnly={outcome.mode === 'recommendation'} rows={3} value={outcome.action} onChange={(event) => setOutcome({ ...outcome, action: event.target.value })}/></label>
          <label>Observed result<select value={outcome.result} onChange={(event) => setOutcome({ ...outcome, result: event.target.value as 'worked' | 'failed' })}><option value="worked">Worked</option><option value="failed">Failed</option></select></label>
          <label>Notes<textarea rows={3} value={outcome.notes} onChange={(event) => setOutcome({ ...outcome, notes: event.target.value })}/></label>
          {outcome.mode === 'manual' && <label>Reason for recording a manual outcome<textarea required minLength={10} maxLength={1000} rows={3} value={outcome.reason} onChange={(event) => setOutcome({ ...outcome, reason: event.target.value })}/></label>}
          <p className="form-note">{outcome.mode === 'manual' ? 'The manual outcome is saved in the incident audit trail.' : 'This updates the scorecard. Confirmed experience is sent to Hindsight when configured.'}</p>
          {outcome.result === 'failed' && <p className="form-note">The incident remains under investigation.</p>}
          {formError && <p className="session-error" role="alert">{formError}</p>}
          <div className="modal-actions"><button type="button" disabled={busy} onClick={() => setShowResolve(false)}>Cancel</button><button className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save outcome'}</button></div>
        </form>
      </Modal>}
    </div>
  )
}
