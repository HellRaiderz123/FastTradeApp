import { useEffect, useState } from 'react'
import { getConfig, saveConfig } from '../api/client'

export default function Settings() {
  const [host, setHost] = useState('')
  const [token, setToken] = useState('')
  const [saved, setSaved] = useState(false)
  const [showToken, setShowToken] = useState(false)
  const [overlayEnabled, setOverlayEnabled] = useState(true)

  useEffect(() => {
    getConfig().then((cfg) => {
      setHost(cfg.host)
      setToken(cfg.token)
    })
    chrome.storage.local.get(['overlayEnabled']).then((res) => {
      setOverlayEnabled(res.overlayEnabled !== false)
    })
  }, [])

  const handleSave = async () => {
    await saveConfig(host, token)
    await chrome.storage.local.set({ overlayEnabled })
    setSaved(true)
    setTimeout(() => setSaved(false), 2000)
  }

  const toggleOverlay = async () => {
    const newVal = !overlayEnabled
    setOverlayEnabled(newVal)
    await chrome.storage.local.set({ overlayEnabled: newVal })
    // Notify content script
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    if (tab?.id && tab.url?.includes('kite.zerodha.com')) {
      chrome.tabs.sendMessage(tab.id, { type: 'FT_TOGGLE', enabled: newVal })
    }
  }

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="text-center">
        <div className="text-2xl mb-1">⚙️</div>
        <div className="text-sm text-gray-400">Extension Settings</div>
      </div>

      {/* API Host */}
      <div>
        <label className="block text-xs text-gray-400 mb-1.5">API Host</label>
        <input
          type="text"
          value={host}
          onChange={(e) => setHost(e.target.value)}
          placeholder="https://your-server.ngrok-free.dev"
          className="input-field"
        />
      </div>

      {/* Auth Token */}
      <div>
        <label className="block text-xs text-gray-400 mb-1.5">Auth Token</label>
        <div className="relative">
          <input
            type={showToken ? 'text' : 'password'}
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="JWT token from FastTrade"
            className="input-field pr-10"
          />
          <button
            onClick={() => setShowToken(!showToken)}
            className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-500 hover:text-gray-300 p-1"
          >
            {showToken ? '🙈' : '👁️'}
          </button>
        </div>
      </div>

      {/* Save Button */}
      <button
        onClick={handleSave}
        className={`w-full py-2.5 rounded-lg font-medium transition-all ${
          saved
            ? 'bg-green-500 text-white'
            : 'btn-primary'
        }`}
      >
        {saved ? '✓ Saved!' : '💾 Save Settings'}
      </button>

      {/* Broker Overlay Toggle */}
      <div className="card">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="text-lg">🔗</span>
            <div>
              <div className="text-sm font-medium text-gray-200">Broker Overlay</div>
              <div className="text-xs text-gray-500">Show badges on Zerodha Kite</div>
            </div>
          </div>
          <button
            onClick={toggleOverlay}
            className={`w-12 h-6 rounded-full transition-all relative ${
              overlayEnabled ? 'bg-green-500' : 'bg-gray-600'
            }`}
          >
            <div
              className={`absolute top-1 w-4 h-4 rounded-full bg-white transition-all ${
                overlayEnabled ? 'left-7' : 'left-1'
              }`}
            />
          </button>
        </div>
      </div>

      {/* Info Cards */}
      <div className="space-y-2">
        <div className="card">
          <div className="flex items-start gap-2">
            <span className="text-lg">💡</span>
            <div className="text-xs text-gray-400">
              <div className="font-medium text-gray-300 mb-1">How to get your token</div>
              Open FastTrade web app → Settings → API Token
            </div>
          </div>
        </div>

        <div className="card">
          <div className="flex items-start gap-2">
            <span className="text-lg">🔒</span>
            <div className="text-xs text-gray-400">
              <div className="font-medium text-gray-300 mb-1">Security</div>
              Your token is stored locally and never shared
            </div>
          </div>
        </div>
      </div>

      {/* Version Info */}
      <div className="pt-4 border-t border-gray-800">
        <div className="text-center text-xs text-gray-600">
          <div>FastTrade Extension v0.3.0</div>
          <div className="mt-1">
            <a
              href="https://github.com/user/fasttrade"
              target="_blank"
              rel="noopener noreferrer"
              className="text-green-500/70 hover:text-green-400"
            >
              View on GitHub
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}
