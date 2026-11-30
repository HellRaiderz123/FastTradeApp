import { useState } from 'react'
import { fetchLTP, createAlert } from '../api/client'

export default function QuickLTP() {
  const [symbol, setSymbol] = useState('')
  const [result, setResult] = useState<{ symbol: string; ltp: number; source: string } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [alertPrice, setAlertPrice] = useState('')
  const [alertOperator, setAlertOperator] = useState<'above' | 'below'>('above')
  const [alertCreated, setAlertCreated] = useState(false)

  const handleSearch = async () => {
    if (!symbol.trim()) return
    setLoading(true)
    setError('')
    setAlertCreated(false)
    try {
      const data = await fetchLTP(symbol.toUpperCase())
      setResult(data)
      setAlertPrice(data.ltp.toFixed(2))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to fetch')
      setResult(null)
    } finally {
      setLoading(false)
    }
  }

  const handleCreateAlert = async () => {
    if (!result || !alertPrice) return
    try {
      await createAlert({
        ticker: result.symbol,
        condition: { operator: alertOperator, price: parseFloat(alertPrice) },
        name: `${result.symbol} ${alertOperator} ${alertPrice}`,
      })
      setAlertCreated(true)
      setTimeout(() => setAlertCreated(false), 3000)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to create alert')
    }
  }

  const quickSymbols = ['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK']

  return (
    <div className="space-y-4">
      {/* Search Input */}
      <div className="flex gap-2">
        <input
          type="text"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value.toUpperCase())}
          onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
          placeholder="Enter symbol..."
          className="input-field flex-1"
        />
        <button
          onClick={handleSearch}
          disabled={loading}
          className="btn-primary px-4 disabled:opacity-50"
        >
          {loading ? (
            <span className="inline-block w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
          ) : (
            'Get'
          )}
        </button>
      </div>

      {/* Quick Symbols */}
      <div className="flex flex-wrap gap-1.5">
        {quickSymbols.map((s) => (
          <button
            key={s}
            onClick={() => { setSymbol(s); }}
            className="px-2 py-1 text-xs rounded-md bg-gray-800/50 text-gray-400 hover:text-white hover:bg-gray-700/50 transition-colors"
          >
            {s}
          </button>
        ))}
      </div>

      {error && (
        <div className="card gradient-card-red">
          <span className="text-red-400 text-sm">⚠️ {error}</span>
        </div>
      )}

      {/* Result Card */}
      {result && (
        <div className="card gradient-card space-y-4">
          <div className="flex justify-between items-start">
            <div>
              <div className="text-xl font-bold text-white">{result.symbol}</div>
              <div className="text-xs text-gray-500">Source: {result.source}</div>
            </div>
            <div className="text-right">
              <div className="text-2xl font-bold font-mono text-green-400">
                ₹{result.ltp.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
              </div>
            </div>
          </div>
          
          {/* Alert Section */}
          <div className="pt-3 border-t border-gray-700/50">
            <div className="text-xs text-gray-400 mb-2 flex items-center gap-1">
              <span>🔔</span> Set Price Alert
            </div>
            <div className="flex gap-2">
              <select
                value={alertOperator}
                onChange={(e) => setAlertOperator(e.target.value as 'above' | 'below')}
                className="input-field w-24"
              >
                <option value="above">Above ↑</option>
                <option value="below">Below ↓</option>
              </select>
              <input
                type="number"
                value={alertPrice}
                onChange={(e) => setAlertPrice(e.target.value)}
                className="input-field flex-1 font-mono"
              />
              <button
                onClick={handleCreateAlert}
                className={`px-3 rounded-lg font-medium transition-all ${
                  alertCreated
                    ? 'bg-green-500 text-white'
                    : 'bg-yellow-500/20 text-yellow-400 hover:bg-yellow-500/30'
                }`}
              >
                {alertCreated ? '✓' : '🔔'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Empty State */}
      {!result && !error && (
        <div className="text-center py-8">
          <div className="text-5xl mb-3">🔍</div>
          <div className="text-gray-500 text-sm">Enter a symbol to get live price</div>
        </div>
      )}
    </div>
  )
}
