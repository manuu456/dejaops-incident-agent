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

export type ApiIncident = {
  id: string
  display_id: string
  service: string
  environment: string
  title: string
  symptoms: string
  logs: string
  status: string
  cause: string | null
  created_at: string
}

export type Diagnosis = {
  recommendation_id?: string
  decision?: 'accepted' | 'rejected' | null
  memories: Array<Record<string, unknown>>
  hypotheses: Array<{ cause: string; confidence: number; status?: string }>
  check: { name: string; result: string; source: 'simulation' | 'unavailable' }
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
  me: (signal?: AbortSignal) => request('/auth/me', { signal }) as Promise<Account>,
  login: (email: string, password: string) =>
    request('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }) as Promise<Account>,
  logout: () => request('/auth/logout', { method: 'POST' }) as Promise<void>,
  listIncidents: (signal?: AbortSignal) => request('/incidents', { signal }) as Promise<ApiIncident[]>,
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
    cause: string; action: string; result: 'worked' | 'failed'; notes: string; mode?: 'manual'; reason?: string
  }) => request(`/incidents/${encodeURIComponent(id)}/resolve`, { method: 'POST', body: JSON.stringify(payload) }) as
    Promise<{ status: string; memory_message?: string }>,
}
