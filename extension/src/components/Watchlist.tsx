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

  if (error) return <div className="text-red-400 text-sm">{error}</div>
  if (loading && watchlists.length === 0) return <div className="text-gray-400">Loading...</div>

  return (
    <div className="space-y-3">
      <select
        value={selected || ''}
        onChange={(e) => setSelected(Number(e.target.value))}
        className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-sm"
      >
        {watchlists.map((w) => (
          <option key={w.id} value={w.id}>{w.name}</option>
        ))}
      </select>

      <div className="space-y-1">
        {quotes.map((q) => (
          <div key={q.symbol} className="flex justify-between items-center bg-gray-800 rounded px-2 py-1.5">
            <span className="font-medium text-sm">{q.symbol}</span>
            <div className="text-right">
              <div className="font-mono text-sm">₹{q.ltp.toFixed(2)}</div>
              <div className={`text-xs ${q.change >= 0 ? 'text-profit' : 'text-loss'}`}>
                {q.change >= 0 ? '+' : ''}{q.change.toFixed(2)} ({q.change_percent.toFixed(2)}%)
              </div>
            </div>
          </div>
        ))}
        {quotes.length === 0 && !loading && (
          <div className="text-gray-500 text-sm text-center py-4">No quotes available</div>
        )}
      </div>
    </div>
  )
}
