const DEFAULT_HOST = 'https://unalliterative-tiera-aeroscopically.ngrok-free.dev'

interface Config {
  host: string
  token: string
}

async function getConfig(): Promise<Config> {
  const result = await chrome.storage.local.get(['host', 'token'])
  return {
    host: result.host || DEFAULT_HOST,
    token: result.token || '',
  }
}

async function api<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const { host, token } = await getConfig()
  const res = await fetch(`${host}${endpoint}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      'ngrok-skip-browser-warning': 'true',
      ...options?.headers,
    },
  })
  if (!res.ok) throw new Error(`API error: ${res.status}`)
  return res.json()
}

// Types
export interface Watchlist {
  id: number
  name: string
  symbols: string[]
}

export interface Quote {
  symbol: string
  ltp: number | null
  change: number | null
  change_percent: number | null
  error?: string
}

export interface ScannerStrategy {
  id: number
  name: string
  symbol: string
  timeframe: string
  is_active: boolean
  last_signal_count?: number
}

export interface Holding {
  symbol: string
  quantity: number
  avg_price: number
  current_price: number
  pnl: number
  pnl_percent: number
}

export interface GreeksResult {
  delta: number
  gamma: number
  theta: number
  vega: number
  rho: number
  premium: number
}

export interface Alert {
  id: number
  name: string
  ticker: string
  condition: { operator: string; price: number }
  is_enabled: boolean
  triggered_at?: string
}

export interface AIAnalysis {
  symbol: string
  score: number
  recommendation: string
  summary: string
}

// API functions
export const fetchWatchlists = () => 
  api<{ watchlists: Watchlist[]; total: number }>('/watchlists').then(res => res.watchlists)

export const fetchQuotes = (watchlistId: number) =>
  api<{ quotes: Quote[] }>(`/watchlists/${watchlistId}/quotes`)

export const fetchLTP = (symbol: string) =>
  api<{ symbol: string; ltp: number; source: string }>(`/market/ltp/${symbol}`)

export const fetchScannerStrategies = () =>
  api<{ strategies: ScannerStrategy[] }>('/condition-scanner/strategies')

export const fetchHoldings = () =>
  api<{ holdings: Holding[]; count: number }>('/holdings').then(res => res.holdings)

export const fetchGreeks = (params: {
  spot: number
  strike: number
  expiry_days: number
  volatility: number
  option_type: 'CE' | 'PE'
}) => api<GreeksResult>('/greeks/single', { 
  method: 'POST', 
  body: JSON.stringify({ ...params, type: 'BUY', quantity: 1 }) 
})

export const fetchAlerts = () =>
  api<{ alerts: Alert[] }>('/alerts/list').then(res => res.alerts || [])

export const createAlert = (params: {
  ticker: string
  condition: { operator: string; price: number }
  name?: string
}) => api<Alert>('/alerts/create', { method: 'POST', body: JSON.stringify(params) })

export const deleteAlert = (id: number) =>
  api<void>(`/alerts/${id}`, { method: 'DELETE' })

export const fetchSimpleAI = (symbol: string) =>
  api<{ symbol: string; total: number; accuracy_pct: number | null; decisions: Array<{ action: string; confidence: number; rationale: string; analysed_at: string }> }>(`/ai-analysis/history/${symbol}`)

export const fetchOptionsChain = (symbol: string, expiry?: string) =>
  api<{ symbol: string; expiry: string; spot: number; chain: Array<{ strike: number; ce_ltp: number; ce_iv: number; ce_delta: number; pe_ltp: number; pe_iv: number; pe_delta: number }> }>(
    `/options/real/chain/${symbol}${expiry ? `?expiry=${expiry}` : ''}`
  )

export const fetchExpiries = (symbol: string) =>
  api<{ symbol: string; expiries: string[] }>(`/options/real/expiries/${symbol}`)

export const createPaperTrade = (params: {
  symbol: string
  action: 'BUY' | 'SELL'
  quantity: number
  price: number
  source?: string
}) => api<{ id: number; symbol: string }>('/holdings', { method: 'POST', body: JSON.stringify({ ...params, source: params.source || 'extension' }) })

export const saveConfig = (host: string, token: string) =>
  chrome.storage.local.set({ host, token })

export { getConfig }
