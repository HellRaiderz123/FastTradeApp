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
  ltp: number
  change: number
  change_percent: number
}

export interface ScannerStrategy {
  id: number
  name: string
  symbol: string
  timeframe: string
  is_active: boolean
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

// API functions
export const fetchWatchlists = () => api<Watchlist[]>('/watchlists')

export const fetchQuotes = (watchlistId: number) =>
  api<{ quotes: Quote[] }>(`/watchlists/${watchlistId}/quotes`)

export const fetchLTP = (symbol: string) =>
  api<{ symbol: string; ltp: number; source: string }>(`/market/ltp/${symbol}`)

export const fetchScannerStrategies = () =>
  api<{ strategies: ScannerStrategy[] }>('/condition-scanner/strategies')

export const fetchHoldings = () =>
  api<{ holdings: Holding[] }>('/holdings')

export const fetchGreeks = (params: {
  spot_price: number
  strike_price: number
  time_to_expiry: number
  risk_free_rate: number
  volatility: number
  option_type: 'CE' | 'PE'
}) => api<GreeksResult>('/greeks/single', { method: 'POST', body: JSON.stringify(params) })

export const saveConfig = (host: string, token: string) =>
  chrome.storage.local.set({ host, token })

export { getConfig }
