import { useState } from 'react'
import { fetchOptionsChain, fetchExpiries } from '../api/client'

interface ChainRow {
  strike: number
  ce_ltp: number
  ce_iv: number
  ce_delta: number
  pe_ltp: number
  pe_iv: number
  pe_delta: number
}

export default function OptionsChain() {
  const [symbol, setSymbol] = useState('NIFTY')
  const [expiries, setExpiries] = useState<string[]>([])
  const [selectedExpiry, setSelectedExpiry] = useState('')
  const [chain, setChain] = useState<ChainRow[]>([])
  const [spot, setSpot] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const loadExpiries = async () => {
    setLoading(true)
    setError('')
    try {
      const data = await fetchExpiries(symbol.toUpperCase())
      setExpiries(data.expiries || [])
      if (data.expiries?.length > 0) {
        setSelectedExpiry(data.expiries[0])
        loadChain(data.expiries[0])
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load')
    } finally {
      setLoading(false)
    }
  }

  const loadChain = async (expiry: string) => {
    setLoading(true)
    setError('')
    try {
      const data = await fetchOptionsChain(symbol.toUpperCase(), expiry)
      setSpot(data.spot || 0)
      const allStrikes = data.chain || []
      const atmIndex = allStrikes.findIndex(r => r.strike >= (data.spot || 0))
      const start = Math.max(0, atmIndex - 3)
      const end = Math.min(allStrikes.length, atmIndex + 4)
      setChain(allStrikes.slice(start, end))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load')
    } finally {
      setLoading(false)
    }
  }

  const quickSymbols = ['NIFTY', 'BANKNIFTY', 'FINNIFTY']

  return (
    <div className="space-y-3">
      {/* Symbol Input */}
      <div className="flex gap-2">
        <input
          type="text"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value.toUpperCase())}
          placeholder="Symbol"
          className="input-field flex-1"
        />
        <button
          onClick={loadExpiries}
          disabled={loading}
          className="btn-primary px-4 disabled:opacity-50"
        >
          {loading ? '...' : 'Load'}
        </button>
      </div>

      {/* Quick Symbols */}
      <div className="flex gap-1.5">
        {quickSymbols.map((s) => (
          <button
            key={s}
            onClick={() => setSymbol(s)}
            className={`flex-1 px-2 py-1.5 text-xs rounded-lg transition-colors ${
              symbol === s
                ? 'bg-green-500/20 text-green-400 border border-green-500/30'
                : 'bg-gray-800/50 text-gray-400 hover:text-white'
            }`}
          >
            {s}
          </button>
        ))}
      </div>

      {/* Expiry Selector */}
      {expiries.length > 0 && (
        <select
          value={selectedExpiry}
          onChange={(e) => { setSelectedExpiry(e.target.value); loadChain(e.target.value); }}
          className="input-field"
        >
          {expiries.map((exp) => (
            <option key={exp} value={exp}>{exp}</option>
          ))}
        </select>
      )}

      {/* Spot Price */}
      {spot > 0 && (
        <div className="card gradient-card text-center">
          <div className="text-xs text-gray-400">Spot Price</div>
          <div className="text-xl font-bold font-mono text-green-400">
            ₹{spot.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
          </div>
        </div>
      )}

      {error && (
        <div className="card gradient-card-red">
          <span className="text-red-400 text-sm">⚠️ {error}</span>
        </div>
      )}

      {/* Chain Table */}
      {chain.length > 0 && (
        <div className="card p-2">
          {/* Header */}
          <div className="grid grid-cols-7 gap-1 text-[10px] text-gray-500 text-center mb-2 pb-2 border-b border-gray-700/50">
            <span>Δ</span>
            <span>IV</span>
            <span className="text-green-400">CE</span>
            <span className="font-bold text-white">Strike</span>
            <span className="text-red-400">PE</span>
            <span>IV</span>
            <span>Δ</span>
          </div>
          {/* Rows */}
          <div className="space-y-1">
            {chain.map((row) => {
              const isATM = Math.abs(row.strike - spot) < (symbol === 'BANKNIFTY' ? 100 : 50)
              return (
                <div
                  key={row.strike}
                  className={`grid grid-cols-7 gap-1 text-center py-1.5 rounded-lg text-xs ${
                    isATM ? 'bg-yellow-500/10 border border-yellow-500/20' : ''
                  }`}
                >
                  <span className="text-green-400/70 font-mono">{(row.ce_delta || 0).toFixed(2)}</span>
                  <span className="text-gray-500 font-mono">{(row.ce_iv || 0).toFixed(0)}</span>
                  <span className="text-green-400 font-mono font-semibold">{(row.ce_ltp || 0).toFixed(0)}</span>
                  <span className={`font-bold font-mono ${isATM ? 'text-yellow-400' : 'text-white'}`}>
                    {row.strike}
                  </span>
                  <span className="text-red-400 font-mono font-semibold">{(row.pe_ltp || 0).toFixed(0)}</span>
                  <span className="text-gray-500 font-mono">{(row.pe_iv || 0).toFixed(0)}</span>
                  <span className="text-red-400/70 font-mono">{(row.pe_delta || 0).toFixed(2)}</span>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Empty State */}
      {!loading && chain.length === 0 && expiries.length === 0 && (
        <div className="text-center py-6">
          <div className="text-4xl mb-2">⛓️</div>
          <div className="text-gray-500 text-sm">Select a symbol and load chain</div>
        </div>
      )}
    </div>
  )
}
