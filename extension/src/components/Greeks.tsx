import { useState } from 'react'
import { fetchGreeks, GreeksResult } from '../api/client'

export default function Greeks() {
  const [spotPrice, setSpotPrice] = useState('24500')
  const [strikePrice, setStrikePrice] = useState('24500')
  const [daysToExpiry, setDaysToExpiry] = useState('7')
  const [volatility, setVolatility] = useState('15')
  const [optionType, setOptionType] = useState<'CE' | 'PE'>('CE')
  const [result, setResult] = useState<GreeksResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const handleCalculate = async () => {
    setLoading(true)
    setError('')
    try {
      const data = await fetchGreeks({
        spot: parseFloat(spotPrice),
        strike: parseFloat(strikePrice),
        expiry_days: parseInt(daysToExpiry),
        volatility: parseFloat(volatility),
        option_type: optionType,
      })
      setResult(data)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Calculation failed')
      setResult(null)
    } finally {
      setLoading(false)
    }
  }

  const presets = [
    { label: 'NIFTY ATM', spot: '24500', strike: '24500' },
    { label: 'BANKNIFTY ATM', spot: '52000', strike: '52000' },
  ]

  return (
    <div className="space-y-4">
      {/* Input Grid */}
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">Spot Price</label>
          <input
            type="number"
            value={spotPrice}
            onChange={(e) => setSpotPrice(e.target.value)}
            className="input-field font-mono"
          />
        </div>
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">Strike Price</label>
          <input
            type="number"
            value={strikePrice}
            onChange={(e) => setStrikePrice(e.target.value)}
            className="input-field font-mono"
          />
        </div>
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">Days to Expiry</label>
          <input
            type="number"
            value={daysToExpiry}
            onChange={(e) => setDaysToExpiry(e.target.value)}
            className="input-field font-mono"
          />
        </div>
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">IV %</label>
          <input
            type="number"
            value={volatility}
            onChange={(e) => setVolatility(e.target.value)}
            className="input-field font-mono"
          />
        </div>
      </div>

      {/* Option Type Toggle */}
      <div className="flex gap-2">
        <button
          onClick={() => setOptionType('CE')}
          className={`flex-1 py-2.5 rounded-lg text-sm font-semibold transition-all ${
            optionType === 'CE'
              ? 'bg-gradient-to-r from-green-500 to-emerald-600 text-white shadow-lg shadow-green-500/30'
              : 'bg-gray-800/50 text-gray-400 hover:text-white'
          }`}
        >
          📈 CALL (CE)
        </button>
        <button
          onClick={() => setOptionType('PE')}
          className={`flex-1 py-2.5 rounded-lg text-sm font-semibold transition-all ${
            optionType === 'PE'
              ? 'bg-gradient-to-r from-red-500 to-rose-600 text-white shadow-lg shadow-red-500/30'
              : 'bg-gray-800/50 text-gray-400 hover:text-white'
          }`}
        >
          📉 PUT (PE)
        </button>
      </div>

      {/* Calculate Button */}
      <button
        onClick={handleCalculate}
        disabled={loading}
        className="btn-primary w-full disabled:opacity-50"
      >
        {loading ? (
          <span className="inline-flex items-center gap-2">
            <span className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
            Calculating...
          </span>
        ) : (
          '🧮 Calculate Greeks'
        )}
      </button>

      {error && (
        <div className="card gradient-card-red">
          <span className="text-red-400 text-sm">⚠️ {error}</span>
        </div>
      )}

      {/* Results */}
      {result && (
        <div className="card gradient-card-blue space-y-3">
          <div className="text-center pb-3 border-b border-blue-500/20">
            <div className="text-xs text-gray-400 mb-1">Premium</div>
            <div className="text-3xl font-bold font-mono text-blue-400">
              ₹{result.premium.toFixed(2)}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3 text-sm">
            <div className="flex justify-between items-center p-2 rounded-lg bg-gray-800/30">
              <span className="text-gray-400">Delta (Δ)</span>
              <span className="font-mono font-semibold text-white">{result.delta.toFixed(4)}</span>
            </div>
            <div className="flex justify-between items-center p-2 rounded-lg bg-gray-800/30">
              <span className="text-gray-400">Gamma (Γ)</span>
              <span className="font-mono font-semibold text-white">{result.gamma.toFixed(6)}</span>
            </div>
            <div className="flex justify-between items-center p-2 rounded-lg bg-gray-800/30">
              <span className="text-gray-400">Theta (Θ)</span>
              <span className="font-mono font-semibold text-red-400">{result.theta.toFixed(2)}</span>
            </div>
            <div className="flex justify-between items-center p-2 rounded-lg bg-gray-800/30">
              <span className="text-gray-400">Vega (ν)</span>
              <span className="font-mono font-semibold text-white">{result.vega.toFixed(2)}</span>
            </div>
          </div>
        </div>
      )}

      {/* Presets */}
      <div className="flex gap-2">
        {presets.map((p) => (
          <button
            key={p.label}
            onClick={() => { setSpotPrice(p.spot); setStrikePrice(p.strike); }}
            className="flex-1 px-3 py-1.5 text-xs rounded-lg bg-gray-800/50 text-gray-400 hover:text-white hover:bg-gray-700/50 transition-colors"
          >
            {p.label}
          </button>
        ))}
      </div>
    </div>
  )
}
