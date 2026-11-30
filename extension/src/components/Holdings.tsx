import { useEffect, useState } from 'react'
import { fetchHoldings, Holding } from '../api/client'

export default function Holdings() {
  const [holdings, setHoldings] = useState<Holding[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    loadHoldings()
  }, [])

  const loadHoldings = async () => {
    setLoading(true)
    setError('')
    try {
      const data = await fetchHoldings()
      setHoldings(data)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to fetch')
    } finally {
      setLoading(false)
    }
  }

  const totalPnl = holdings.reduce((sum, h) => sum + (h.pnl || 0), 0)
  const totalValue = holdings.reduce((sum, h) => sum + (h.current_price || 0) * (h.quantity || 0), 0)
  const totalInvested = holdings.reduce((sum, h) => sum + (h.avg_price || 0) * (h.quantity || 0), 0)
  const totalPnlPercent = totalInvested > 0 ? (totalPnl / totalInvested) * 100 : 0

  if (error) {
    return (
      <div className="card gradient-card-red">
        <span className="text-red-400 text-sm">⚠️ {error}</span>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="space-y-3">
        <div className="h-24 rounded-xl shimmer" />
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-16 rounded-xl shimmer" />
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-4">
      {/* Portfolio Summary */}
      <div className={`card ${totalPnl >= 0 ? 'gradient-card' : 'gradient-card-red'}`}>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <div className="text-xs text-gray-400 mb-1">Portfolio Value</div>
            <div className="text-xl font-bold font-mono text-white">
              ₹{totalValue.toLocaleString('en-IN', { maximumFractionDigits: 0 })}
            </div>
          </div>
          <div className="text-right">
            <div className="text-xs text-gray-400 mb-1">Total P&L</div>
            <div className={`text-xl font-bold font-mono ${totalPnl >= 0 ? 'text-green-400' : 'text-red-400'}`}>
              {totalPnl >= 0 ? '+' : ''}₹{totalPnl.toLocaleString('en-IN', { maximumFractionDigits: 0 })}
            </div>
            <div className={`text-xs ${totalPnl >= 0 ? 'text-green-400/70' : 'text-red-400/70'}`}>
              {totalPnl >= 0 ? '↑' : '↓'} {Math.abs(totalPnlPercent).toFixed(2)}%
            </div>
          </div>
        </div>
      </div>

      {/* Holdings List */}
      <div className="space-y-2 max-h-[260px] overflow-y-auto pr-1">
        {holdings.map((h) => (
          <div key={h.symbol} className="card hover:border-gray-600/50 transition-all">
            <div className="flex justify-between items-center">
              <div>
                <div className="font-semibold text-sm text-white">{h.symbol}</div>
                <div className="text-xs text-gray-500">
                  {h.quantity} × ₹{(h.avg_price || 0).toFixed(2)}
                </div>
              </div>
              <div className="text-right">
                <div className="font-mono text-sm text-white">
                  ₹{(h.current_price || 0).toFixed(2)}
                </div>
                <div className={`text-xs font-medium ${(h.pnl || 0) >= 0 ? 'text-green-400' : 'text-red-400'}`}>
                  {(h.pnl || 0) >= 0 ? '+' : ''}₹{(h.pnl || 0).toFixed(0)} ({(h.pnl_percent || 0).toFixed(1)}%)
                </div>
              </div>
            </div>
          </div>
        ))}
        {holdings.length === 0 && (
          <div className="text-center py-8">
            <div className="text-4xl mb-2">📭</div>
            <div className="text-gray-500 text-sm">No holdings found</div>
            <div className="text-gray-600 text-xs mt-1">Paper trade to add positions</div>
          </div>
        )}
      </div>

      {/* Refresh Button */}
      <button onClick={loadHoldings} className="btn-secondary w-full text-sm">
        ↻ Refresh
      </button>
    </div>
  )
}
