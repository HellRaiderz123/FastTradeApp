import { useEffect, useState } from 'react'
import { fetchScannerStrategies, ScannerStrategy } from '../api/client'

export default function Scanner() {
  const [strategies, setStrategies] = useState<ScannerStrategy[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    fetchScannerStrategies()
      .then((data) => setStrategies(data.strategies))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  if (error) return <div className="text-red-400 text-sm">{error}</div>
  if (loading) return <div className="text-gray-400">Loading scanners...</div>

  const active = strategies.filter((s) => s.is_active)
  const inactive = strategies.filter((s) => !s.is_active)

  return (
    <div className="space-y-3">
      <div className="flex justify-between items-center">
        <span className="text-sm text-gray-400">Scanner Strategies</span>
        <span className="text-xs bg-green-600 px-2 py-0.5 rounded">{active.length} active</span>
      </div>

      {active.length > 0 && (
        <div className="space-y-1">
          <div className="text-xs text-green-400 font-medium">Active</div>
          {active.map((s) => (
            <div key={s.id} className="bg-gray-800 rounded px-2 py-1.5 flex justify-between">
              <span className="text-sm font-medium">{s.name}</span>
              <span className="text-xs text-gray-400">{s.symbol} • {s.timeframe}</span>
            </div>
          ))}
        </div>
      )}

      {inactive.length > 0 && (
        <div className="space-y-1">
          <div className="text-xs text-gray-500 font-medium">Inactive</div>
          {inactive.slice(0, 5).map((s) => (
            <div key={s.id} className="bg-gray-800/50 rounded px-2 py-1.5 flex justify-between opacity-60">
              <span className="text-sm">{s.name}</span>
              <span className="text-xs text-gray-500">{s.symbol}</span>
            </div>
          ))}
          {inactive.length > 5 && (
            <div className="text-xs text-gray-500 text-center">+{inactive.length - 5} more</div>
          )}
        </div>
      )}

      {strategies.length === 0 && (
        <div className="text-gray-500 text-sm text-center py-4">No scanner strategies found</div>
      )}
    </div>
  )
}
