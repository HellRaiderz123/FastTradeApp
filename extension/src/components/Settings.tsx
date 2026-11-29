import { useEffect, useState } from 'react'
import { getConfig, saveConfig } from '../api/client'

export default function Settings() {
  const [host, setHost] = useState('')
  const [token, setToken] = useState('')
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    getConfig().then((cfg) => {
      setHost(cfg.host)
      setToken(cfg.token)
    })
  }, [])

  const handleSave = async () => {
    await saveConfig(host, token)
    setSaved(true)
    setTimeout(() => setSaved(false), 2000)
  }

  return (
    <div className="space-y-4">
      <div>
        <label className="block text-xs text-gray-400 mb-1">API Host</label>
        <input
          type="text"
          value={host}
          onChange={(e) => setHost(e.target.value)}
          placeholder="https://your-server.ngrok-free.dev"
          className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-sm"
        />
      </div>

      <div>
        <label className="block text-xs text-gray-400 mb-1">Auth Token</label>
        <input
          type="password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          placeholder="JWT token from FastTrade"
          className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-sm"
        />
      </div>

      <button
        onClick={handleSave}
        className="w-full bg-green-600 hover:bg-green-700 py-2 rounded text-sm font-medium"
      >
        {saved ? '✓ Saved!' : 'Save Settings'}
      </button>

      <div className="text-xs text-gray-500 space-y-1">
        <p>Get your token from FastTrade web app → Settings → API Token</p>
        <p>Default host: ngrok tunnel URL</p>
      </div>
    </div>
  )
}
