export const API_BASE = import.meta.env.VITE_DEJAOPS_API_URL ?? '/api'

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request(path: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers, credentials: 'include' })
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    const message = typeof body.detail === 'string' ? body.detail : `Request failed with status ${response.status}`
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('dejaops:session-expired'))
    throw new ApiError(message, response.status)
  }
  if (response.status === 204) return undefined
  return response.json()
}

export type Account = { id: string; email: string; role: 'admin' | 'operator' | 'viewer' }
export type AuthProvider = 'local' | 'entra'

export type Activity = {
  id: number
  event: 'approve' | 'resolve'
  actor: string
  mode: string | null
  decision: string | null
  result: string | null
  cause: string | null
  action: string | null
  reason: string | null
  created_at: string
}

export type ApiIncident = {
  id: string
  display_id: string
  service: string
  environment: string
  title: string
  symptoms: string
  status: string
  cause: string | null
  created_at: string
}

export type IncidentSummary = { open: number; investigating: number; resolved: number; total: number }
export type IncidentStatusFilter = 'open' | 'investigating' | 'resolved'
type IncidentListOptions = { limit?: number; offset?: number; status?: IncidentStatusFilter; q?: string }

type TriageCheck = {
  title: string
  instructions: string
  distinguishes: Array<{ cause: string; signal: string }>
}

export type DiagnosisTriage = {
  shortlist: Array<{ cause: string }>
  next_check: TriageCheck
  follow_up_check?: TriageCheck
}

export type Diagnosis = {
  recommendation_id?: string
  decision?: 'accepted' | 'rejected' | null
  triage?: DiagnosisTriage | null
  memories: Array<Record<string, unknown>>
  hypotheses: Array<{ cause: string; confidence: number; status?: string }>
  check: {
    name: string; result: string; source: 'simulation' | 'unavailable' | 'azure_monitor'
    observed_at?: string; resource_id?: string; metric_namespace?: string; metric_name?: string
    threshold?: number; value?: number; unit?: string; condition_met?: boolean
  }
  recommendation: {
    cause: string
    status: string
    action: string
    evidence: string[]
    record: { worked: number; failed: number }
    avoid: string[]
    needs_approval: boolean
    needs: string[]
    recent_changes: Array<{ type: string; description: string; created_at: string }>
    memory_requires_reverification: boolean
    memory_reverified: boolean
  }
  steps: Array<{ step: string; tool: string; input: unknown; output: unknown }>
  memory: { enabled: boolean; source: 'hindsight' | 'local_facts' | 'disabled'; available: boolean; message: string }
  tool_calls_used: number
}

export const api = {
  authConfig: (signal?: AbortSignal) => request('/auth/config', { signal }) as Promise<{ provider: AuthProvider }>,
  me: (signal?: AbortSignal) => request('/auth/me', { signal }) as Promise<Account>,
  login: (email: string, password: string) =>
    request('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }) as Promise<Account>,
  logout: () => request('/auth/logout', { method: 'POST' }) as Promise<void>,
  listIncidents: (options: IncidentListOptions = {}, signal?: AbortSignal) => {
    const params = new URLSearchParams({
      limit: String(options.limit ?? 50), offset: String(options.offset ?? 0),
    })
    if (options.status) params.set('status', options.status)
    if (options.q?.trim()) params.set('q', options.q.trim())
    return request(`/incidents?${params}`, { signal }) as Promise<ApiIncident[]>
  },
  incidentSummary: (signal?: AbortSignal) => request('/incidents/summary', { signal }) as Promise<IncidentSummary>,
  getIncident: (id: string, signal?: AbortSignal) =>
    request(`/incidents/${encodeURIComponent(id)}`, { signal }) as Promise<ApiIncident>,
  activity: (id: string, signal?: AbortSignal) =>
    request(`/incidents/${encodeURIComponent(id)}/activity`, { signal }) as Promise<Activity[]>,
  createIncident: (payload: {
    service: string
    environment: string
    title: string
    symptoms: string
    logs: string
  }) => request('/incidents', { method: 'POST', body: JSON.stringify(payload) }) as Promise<ApiIncident>,
  diagnose: (id: string, memoryEnabled: boolean, signal?: AbortSignal) =>
    request(`/incidents/${encodeURIComponent(id)}/diagnose?memory=${memoryEnabled}`, { method: 'POST', signal }) as Promise<Diagnosis>,
  getDiagnosis: async (id: string, signal: AbortSignal): Promise<Diagnosis | null> => {
    try {
      return await request(`/incidents/${encodeURIComponent(id)}/diagnosis`, { signal })
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return null
      throw error
    }
  },
  decision: (id: string, payload: { decision: 'accepted' | 'rejected'; recommendation: string; cause: string; recommendation_id?: string }) =>
    request(`/incidents/${encodeURIComponent(id)}/decision`, { method: 'POST', body: JSON.stringify(payload) }),
  resolve: (id: string, payload: {
    cause: string; action: string; result: 'worked' | 'failed'; notes: string; mode?: 'manual' | 'approved'; reason?: string; recommendation_id?: string
  }) => request(`/incidents/${encodeURIComponent(id)}/resolve`, { method: 'POST', body: JSON.stringify(payload) }) as
    Promise<{ status: string; memory_message?: string }>,
}
