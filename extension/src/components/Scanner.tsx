import { useEffect, useState } from 'react'
import { fetchScannerStrategies, fetchSimpleAI, ScannerStrategy } from '../api/client'

interface AIDecision {
  action: string
  confidence: number
  rationale: string
  analysed_at: string
}

export default function Scanner() {
  const [strategies, setStrategies] = useState<ScannerStrategy[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [aiSymbol, setAiSymbol] = useState('')
  const [aiResult, setAiResult] = useState<{ symbol: string; total: number; accuracy_pct: number | null; decisions: AIDecision[] } | null>(null)
  const [aiLoading, setAiLoading] = useState(false)

  useEffect(() => {
    fetchScannerStrategies()
      .then((data) => setStrategies(data.strategies))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  const active = strategies.filter((s) => s.is_active)
  const inactive = strategies.filter((s) => !s.is_active)

  const handleAIAnalysis = async () => {
    if (!aiSymbol.trim()) return
    setAiLoading(true)
    try {
      const data = await fetchSimpleAI(aiSymbol.toUpperCase())
      setAiResult(data)
    } catch {
      setAiResult(null)
    } finally {
      setAiLoading(false)
    }
  }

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
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-16 rounded-xl shimmer" />
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-4">
      {/* AI Quick Analysis */}
      <div className="card gradient-card-purple">
        <div className="flex items-center gap-2 mb-2">
          <span className="text-lg">🤖</span>
          <span className="text-sm font-medium text-purple-300">AI Analysis History</span>
        </div>
        <div className="flex gap-2">
          <input
            type="text"
            value={aiSymbol}
            onChange={(e) => setAiSymbol(e.target.value.toUpperCase())}
            onKeyDown={(e) => e.key === 'Enter' && handleAIAnalysis()}
            placeholder="Symbol..."
            className="input-field flex-1"
          />
          <button
            onClick={handleAIAnalysis}
            disabled={aiLoading}
            className="px-3 py-2 rounded-lg bg-purple-500/20 text-purple-400 hover:bg-purple-500/30 transition-colors disabled:opacity-50"
          >
            {aiLoading ? '...' : '🔍'}
          </button>
        </div>
        {aiResult && aiResult.decisions.length > 0 && (
          <div className="mt-3 pt-3 border-t border-purple-500/20">
            <div className="flex justify-between items-center mb-1">
              <span className={`text-sm font-bold ${
                aiResult.decisions[0].action === 'BUY' ? 'text-green-400' :
                aiResult.decisions[0].action === 'SELL' ? 'text-red-400' : 'text-yellow-400'
              }`}>
                {aiResult.decisions[0].action} ({aiResult.decisions[0].confidence}%)
              </span>
              {aiResult.accuracy_pct !== null && (
                <span className="text-xs text-gray-400">
                  Accuracy: {aiResult.accuracy_pct}%
                </span>
              )}
            </div>
            <div className="text-xs text-gray-400 line-clamp-2">
              {aiResult.decisions[0].rationale}
            </div>
          </div>
        )}
        {aiResult && aiResult.decisions.length === 0 && (
          <div className="mt-2 text-xs text-gray-500 text-center">
            No AI history for this symbol
          </div>
        )}
      </div>

      {/* Scanner Stats */}
      <div className="flex gap-2">
        <div className="card flex-1 text-center">
          <div className="text-2xl font-bold text-green-400">{active.length}</div>
          <div className="text-xs text-gray-500">Active</div>
        </div>
        <div className="card flex-1 text-center">
          <div className="text-2xl font-bold text-gray-400">{inactive.length}</div>
          <div className="text-xs text-gray-500">Inactive</div>
        </div>
      </div>

      {/* Active Strategies */}
      {active.length > 0 && (
        <div className="space-y-2">
          <div className="text-xs text-green-400 font-medium flex items-center gap-1">
            <span className="w-1.5 h-1.5 rounded-full bg-green-500 pulse-dot"></span>
            Active Scanners
          </div>
          {active.map((s) => (
            <div key={s.id} className="card gradient-card hover:border-green-500/30 transition-all">
              <div className="flex justify-between items-center">
                <div>
                  <div className="font-medium text-sm text-white">{s.name}</div>
                  <div className="text-xs text-gray-500">{s.timeframe}</div>
                </div>
                <div className="text-right">
                  <div className="text-xs text-green-400">● Running</div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Inactive Strategies */}
      {inactive.length > 0 && (
        <div className="space-y-2">
          <div className="text-xs text-gray-500 font-medium">Inactive</div>
          {inactive.slice(0, 3).map((s) => (
            <div key={s.id} className="card opacity-60">
              <div className="flex justify-between items-center">
                <span className="text-sm text-gray-400">{s.name}</span>
                <span className="text-xs text-gray-600">{s.timeframe}</span>
              </div>
            </div>
          ))}
          {inactive.length > 3 && (
            <div className="text-xs text-gray-600 text-center">
              +{inactive.length - 3} more
            </div>
          )}
        </div>
      )}

      {/* Empty State */}
      {strategies.length === 0 && (
        <div className="text-center py-6">
          <div className="text-4xl mb-2">🔍</div>
          <div className="text-gray-500 text-sm">No scanner strategies found</div>
        </div>
      )}
    </div>
  )
}
