import { useState } from 'react'
import Watchlist from '../components/Watchlist'
import QuickLTP from '../components/QuickLTP'
import Scanner from '../components/Scanner'
import Settings from '../components/Settings'

type Tab = 'watchlist' | 'ltp' | 'scanner' | 'settings'

export default function App() {
  const [tab, setTab] = useState<Tab>('watchlist')

  const tabs: { id: Tab; label: string }[] = [
    { id: 'watchlist', label: '📋' },
    { id: 'ltp', label: '💹' },
    { id: 'scanner', label: '🔍' },
    { id: 'settings', label: '⚙️' },
  ]

  return (
    <div className="flex flex-col h-full bg-gray-900 text-white">
      <header className="flex items-center justify-between px-3 py-2 border-b border-gray-700">
        <h1 className="text-lg font-bold text-green-400">FastTrade</h1>
        <nav className="flex gap-1">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`px-2 py-1 rounded text-sm ${
                tab === t.id ? 'bg-gray-700' : 'hover:bg-gray-800'
              }`}
            >
              {t.label}
            </button>
          ))}
        </nav>
      </header>
      <main className="flex-1 overflow-auto p-3">
        {tab === 'watchlist' && <Watchlist />}
        {tab === 'ltp' && <QuickLTP />}
        {tab === 'scanner' && <Scanner />}
        {tab === 'settings' && <Settings />}
      </main>
    </div>
  )
}
