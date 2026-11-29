import { useState } from 'react'
import { fetchLTP } from '../api/client'

export default function QuickLTP() {
  const [symbol, setSymbol] = useState('')
  const [result, setResult] = useState<{ symbol: string; ltp: number; source: string } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const handleSearch = async () => {
    if (!symbol.trim()) return
    setLoading(true)
    setError('')
    try {
      const data = await fetchLTP(symbol.toUpperCase())
      setResult(data)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to fetch')
      setResult(null)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <input
          type="text"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
          placeholder="Enter symbol (e.g., RELIANCE)"
          className="flex-1 bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-sm"
        />
        <button
          onClick={handleSearch}
          disabled={loading}
          className="bg-green-600 hover:bg-green-700 px-3 py-1.5 rounded text-sm font-medium disabled:opacity-50"
        >
          {loading ? '...' : 'Get'}
        </button>
      </div>

      {error && <div className="text-red-400 text-sm">{error}</div>}

      {result && (
        <div className="bg-gray-800 rounded p-3">
          <div className="text-lg font-bold">{result.symbol}</div>
          <div className="text-2xl font-mono text-green-400">₹{result.ltp.toFixed(2)}</div>
          <div className="text-xs text-gray-500 mt-1">Source: {result.source}</div>
        </div>
      )}

      <div className="text-xs text-gray-500">
        Tip: Try NIFTY, BANKNIFTY, RELIANCE, TCS, INFY
      </div>
    </div>
  )
}
