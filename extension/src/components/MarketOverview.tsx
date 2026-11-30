import { useEffect, useState } from 'react'
import { fetchLTP } from '../api/client'

interface MarketData {
  symbol: string
  ltp: number
  label: string
}

export default function MarketOverview() {
  const [data, setData] = useState<MarketData[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    loadMarketData()
    const interval = setInterval(loadMarketData, 30000)
    return () => clearInterval(interval)
  }, [])

  const loadMarketData = async () => {
    const symbols = [
      { symbol: 'NIFTY', label: 'NIFTY' },
      { symbol: 'BANKNIFTY', label: 'BANK' },
      { symbol: 'INDIAVIX', label: 'VIX' },
    ]
    const results: MarketData[] = []
    
    for (const { symbol, label } of symbols) {
      try {
        const res = await fetchLTP(symbol)
        results.push({ symbol, label, ltp: res.ltp })
      } catch {
        results.push({ symbol, label, ltp: 0 })
      }
    }
    
    setData(results)
    setLoading(false)
  }

  if (loading) {
    return (
      <div className="flex gap-3">
        {[1, 2, 3].map((i) => (
          <div key={i} className="w-14 h-8 rounded-lg shimmer" />
        ))}
      </div>
    )
  }

  return (
    <div className="flex gap-2">
      {data.map((item) => (
        <div
          key={item.symbol}
          className={`px-2 py-1 rounded-lg ${
            item.symbol === 'INDIAVIX'
              ? 'gradient-card-yellow'
              : 'gradient-card'
          }`}
        >
          <div className="text-[9px] text-gray-500 font-medium">{item.label}</div>
          <div className={`text-xs font-bold font-mono ${
            item.symbol === 'INDIAVIX' ? 'text-yellow-400' : 'text-green-400'
          }`}>
            {item.ltp > 0 ? item.ltp.toLocaleString('en-IN', { maximumFractionDigits: item.symbol === 'INDIAVIX' ? 2 : 0 }) : '-'}
          </div>
        </div>
      ))}
    </div>
  )
}
