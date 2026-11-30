import { useEffect, useState } from 'react'
import { fetchWatchlists, fetchQuotes, Watchlist as WL, Quote } from '../api/client'

export default function Watchlist() {
  const [watchlists, setWatchlists] = useState<WL[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [quotes, setQuotes] = useState<Quote[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    fetchWatchlists()
      .then((data) => {
        setWatchlists(data)
        if (data.length > 0) setSelected(data[0].id)
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    if (!selected) return
    setLoading(true)
    fetchQuotes(selected)
      .then((data) => setQuotes(data.quotes))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [selected])

  if (error) {
    return (
      <div className="card gradient-card-red">
        <div className="flex items-center gap-2 text-red-400">
          <span>⚠️</span>
          <span className="text-sm">{error}</span>
        </div>
      </div>
    )
  }

  if (loading && watchlists.length === 0) {
    return (
      <div className="space-y-3">
        <div className="h-10 rounded-lg shimmer" />
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-16 rounded-xl shimmer" />
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {/* Watchlist Selector */}
      <div className="relative">
        <select
          value={selected || ''}
          onChange={(e) => setSelected(Number(e.target.value))}
          className="input-field appearance-none pr-8 cursor-pointer"
        >
          {watchlists.map((w) => (
            <option key={w.id} value={w.id}>{w.name}</option>
          ))}
        </select>
        <div className="absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none text-gray-500">
          ▼
        </div>
      </div>

      {/* Quotes List */}
      <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
        {quotes.map((q) => (
          <div
            key={q.symbol}
            className="card hover:border-gray-600/50 transition-all duration-200 cursor-pointer group"
          >
            <div className="flex justify-between items-center">
              <div>
                <div className="font-semibold text-sm text-white group-hover:text-green-400 transition-colors">
                  {q.symbol}
                </div>
                <div className="text-[10px] text-gray-500">NSE</div>
              </div>
              <div className="text-right">
                {q.ltp !== null ? (
                  <>
                    <div className="font-mono font-semibold text-sm text-white">
                      ₹{q.ltp.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </div>
                    <div className={`text-xs font-medium ${(q.change || 0) >= 0 ? 'text-green-400' : 'text-red-400'}`}>
                      {(q.change || 0) >= 0 ? '↑' : '↓'} {Math.abs(q.change || 0).toFixed(2)} ({Math.abs(q.change_percent || 0).toFixed(2)}%)
                    </div>
                  </>
                ) : (
                  <div className="text-xs text-gray-500">{q.error || 'No data'}</div>
                )}
              </div>
            </div>
          </div>
        ))}
        {quotes.length === 0 && !loading && (
          <div className="text-center py-8">
            <div className="text-4xl mb-2">📭</div>
            <div className="text-gray-500 text-sm">No quotes available</div>
          </div>
        )}
      </div>
    </div>
  )
}
