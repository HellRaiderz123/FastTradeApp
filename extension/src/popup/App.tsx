import { useState } from 'react'
import MarketOverview from '../components/MarketOverview'
import Watchlist from '../components/Watchlist'
import QuickLTP from '../components/QuickLTP'
import Holdings from '../components/Holdings'
import Greeks from '../components/Greeks'
import OptionsChain from '../components/OptionsChain'
import PaperTrade from '../components/PaperTrade'
import Scanner from '../components/Scanner'
import Settings from '../components/Settings'

type Tab = 'watchlist' | 'ltp' | 'holdings' | 'greeks' | 'chain' | 'paper' | 'scanner' | 'settings'

export default function App() {
  const [tab, setTab] = useState<Tab>('watchlist')

  const tabs: { id: Tab; label: string; icon: string; title: string }[] = [
    { id: 'watchlist', label: 'Watch', icon: '📋', title: 'Watchlist' },
    { id: 'ltp', label: 'LTP', icon: '💹', title: 'Quick LTP' },
    { id: 'holdings', label: 'Portfolio', icon: '💼', title: 'Holdings' },
    { id: 'greeks', label: 'Greeks', icon: '📊', title: 'Greeks Calculator' },
    { id: 'chain', label: 'Chain', icon: '⛓️', title: 'Options Chain' },
    { id: 'paper', label: 'Trade', icon: '📝', title: 'Paper Trade' },
    { id: 'scanner', label: 'Scan', icon: '🔍', title: 'Scanner' },
    { id: 'settings', label: 'Settings', icon: '⚙️', title: 'Settings' },
  ]

  return (
    <div className="flex flex-col h-full bg-gradient-to-br from-gray-900 via-gray-900 to-gray-800 text-white">
      {/* Header */}
      <header className="px-4 pt-3 pb-2">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-green-400 to-emerald-600 flex items-center justify-center shadow-lg shadow-green-500/30">
              <span className="text-white font-bold text-sm">FT</span>
            </div>
            <div>
              <h1 className="text-lg font-bold bg-gradient-to-r from-green-400 to-emerald-400 bg-clip-text text-transparent">
                FastTrade
              </h1>
              <div className="flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-green-500 pulse-dot"></span>
                <span className="text-[10px] text-gray-500">Live</span>
              </div>
            </div>
          </div>
          <MarketOverview />
        </div>

        {/* Navigation Tabs */}
        <nav className="flex gap-1 overflow-x-auto pb-1 -mx-1 px-1">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              title={t.title}
              className={`flex flex-col items-center min-w-[44px] px-2 py-1.5 rounded-lg text-xs transition-all duration-200 ${
                tab === t.id
                  ? 'bg-gradient-to-b from-green-500/20 to-green-500/5 text-green-400 shadow-inner'
                  : 'text-gray-500 hover:text-gray-300 hover:bg-gray-800/50'
              }`}
            >
              <span className="text-base mb-0.5">{t.icon}</span>
              <span className="font-medium">{t.label}</span>
            </button>
          ))}
        </nav>
      </header>

      {/* Divider */}
      <div className="h-px bg-gradient-to-r from-transparent via-gray-700 to-transparent" />

      {/* Content */}
      <main className="flex-1 overflow-auto p-4">
        {tab === 'watchlist' && <Watchlist />}
        {tab === 'ltp' && <QuickLTP />}
        {tab === 'holdings' && <Holdings />}
        {tab === 'greeks' && <Greeks />}
        {tab === 'chain' && <OptionsChain />}
        {tab === 'paper' && <PaperTrade />}
        {tab === 'scanner' && <Scanner />}
        {tab === 'settings' && <Settings />}
      </main>

      {/* Footer */}
      <footer className="px-4 py-2 border-t border-gray-800/50">
        <div className="flex items-center justify-between text-[10px] text-gray-600">
          <span>FastTrade Extension v0.2.0</span>
          <a href="https://fast-trade-app-59we.vercel.app" target="_blank" rel="noopener noreferrer" className="text-green-500/70 hover:text-green-400">
            Open Dashboard →
          </a>
        </div>
      </footer>
    </div>
  )
}
