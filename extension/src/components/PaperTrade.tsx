import { useState } from 'react'
import { fetchLTP, createPaperTrade } from '../api/client'

export default function PaperTrade() {
  const [symbol, setSymbol] = useState('')
  const [quantity, setQuantity] = useState('1')
  const [action, setAction] = useState<'BUY' | 'SELL'>('BUY')
  const [price, setPrice] = useState('')
  const [loading, setLoading] = useState(false)
  const [success, setSuccess] = useState('')
  const [error, setError] = useState('')

  const handleGetPrice = async () => {
    if (!symbol.trim()) return
    setLoading(true)
    setError('')
    try {
      const data = await fetchLTP(symbol.toUpperCase())
      setPrice(data.ltp.toFixed(2))
    } catch {
      setError('Failed to get price')
    } finally {
      setLoading(false)
    }
  }

  const handleTrade = async () => {
    if (!symbol.trim() || !price || !quantity) {
      setError('Fill all fields')
      return
    }
    setLoading(true)
    setError('')
    setSuccess('')
    try {
      await createPaperTrade({
        symbol: symbol.toUpperCase(),
        action,
        quantity: parseInt(quantity),
        price: parseFloat(price),
        source: 'chrome-extension',
      })
      setSuccess(`${action} ${quantity} ${symbol.toUpperCase()} @ ₹${price}`)
      setTimeout(() => setSuccess(''), 3000)
      setSymbol('')
      setQuantity('1')
      setPrice('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Trade failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="text-center">
        <div className="text-2xl mb-1">📝</div>
        <div className="text-sm text-gray-400">Paper Trading</div>
      </div>

      {/* Symbol Input */}
      <div className="flex gap-2">
        <input
          type="text"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value.toUpperCase())}
          placeholder="Enter symbol..."
          className="input-field flex-1"
        />
        <button
          onClick={handleGetPrice}
          disabled={loading || !symbol}
          className="btn-secondary px-3 disabled:opacity-50"
        >
          LTP
        </button>
      </div>

      {/* Action Toggle */}
      <div className="flex gap-2">
        <button
          onClick={() => setAction('BUY')}
          className={`flex-1 py-3 rounded-xl text-sm font-bold transition-all ${
            action === 'BUY'
              ? 'bg-gradient-to-r from-green-500 to-emerald-600 text-white shadow-lg shadow-green-500/30 scale-[1.02]'
              : 'bg-gray-800/50 text-gray-400 hover:text-white'
          }`}
        >
          📈 BUY
        </button>
        <button
          onClick={() => setAction('SELL')}
          className={`flex-1 py-3 rounded-xl text-sm font-bold transition-all ${
            action === 'SELL'
              ? 'bg-gradient-to-r from-red-500 to-rose-600 text-white shadow-lg shadow-red-500/30 scale-[1.02]'
              : 'bg-gray-800/50 text-gray-400 hover:text-white'
          }`}
        >
          📉 SELL
        </button>
      </div>

      {/* Quantity & Price */}
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">Quantity</label>
          <input
            type="number"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            className="input-field font-mono text-center"
            min="1"
          />
        </div>
        <div>
          <label className="block text-xs text-gray-400 mb-1.5">Price</label>
          <input
            type="number"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder="0.00"
            className="input-field font-mono text-center"
          />
        </div>
      </div>

      {/* Order Value */}
      {price && quantity && (
        <div className="card text-center">
          <div className="text-xs text-gray-400 mb-1">Order Value</div>
          <div className="text-xl font-bold font-mono text-white">
            ₹{(parseFloat(price) * parseInt(quantity || '0')).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
          </div>
        </div>
      )}

      {/* Execute Button */}
      <button
        onClick={handleTrade}
        disabled={loading || !symbol || !price}
        className={`w-full py-3 rounded-xl text-sm font-bold transition-all disabled:opacity-50 ${
          action === 'BUY'
            ? 'bg-gradient-to-r from-green-500 to-emerald-600 text-white shadow-lg shadow-green-500/30'
            : 'bg-gradient-to-r from-red-500 to-rose-600 text-white shadow-lg shadow-red-500/30'
        }`}
      >
        {loading ? (
          <span className="inline-flex items-center gap-2">
            <span className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
            Processing...
          </span>
        ) : (
          `${action} ${symbol.toUpperCase() || 'SYMBOL'}`
        )}
      </button>

      {/* Messages */}
      {error && (
        <div className="card gradient-card-red text-center">
          <span className="text-red-400 text-sm">⚠️ {error}</span>
        </div>
      )}
      {success && (
        <div className="card gradient-card text-center">
          <span className="text-green-400 text-sm">✓ {success}</span>
        </div>
      )}

      {/* Info */}
      <div className="text-center text-xs text-gray-600">
        Paper trades are saved to FastTrade Holdings
      </div>
    </div>
  )
}
