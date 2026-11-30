// FastTrade Overlay for Zerodha Kite
// Injects AI decisions, scanner signals, and quick actions

interface FastTradeData {
  aiDecisions: Map<string, { action: string; confidence: number; rationale: string }>
  scannerSignals: Map<string, { strategy: string; signal: string }>
  alerts: Map<string, { price: number; operator: string }>
}

const data: FastTradeData = {
  aiDecisions: new Map(),
  scannerSignals: new Map(),
  alerts: new Map(),
}

let config = { host: '', token: '' }
let overlayEnabled = true

// Styles for overlay elements
const STYLES = `
.ft-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 600;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  margin-left: 8px;
  cursor: pointer;
  transition: all 0.2s;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}
.ft-badge:hover {
  transform: scale(1.05);
  box-shadow: 0 2px 8px rgba(0,0,0,0.2);
}
.ft-badge-buy {
  background: linear-gradient(135deg, #10b981, #059669);
  color: white;
}
.ft-badge-sell {
  background: linear-gradient(135deg, #ef4444, #dc2626);
  color: white;
}
.ft-badge-hold {
  background: linear-gradient(135deg, #f59e0b, #d97706);
  color: white;
}
.ft-badge-scanner {
  background: linear-gradient(135deg, #8b5cf6, #7c3aed);
  color: white;
}
.ft-badge-alert {
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: white;
  animation: ft-pulse 2s infinite;
}
@keyframes ft-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.7; }
}
.ft-tooltip {
  position: absolute;
  background: linear-gradient(135deg, #1e293b, #0f172a);
  color: white;
  padding: 12px 16px;
  border-radius: 8px;
  font-size: 12px;
  max-width: 280px;
  z-index: 10000;
  box-shadow: 0 4px 20px rgba(0,0,0,0.3);
  border: 1px solid rgba(255,255,255,0.1);
  pointer-events: none;
}
.ft-tooltip-title {
  font-weight: 600;
  margin-bottom: 6px;
  color: #60a5fa;
}
.ft-tooltip-text {
  line-height: 1.5;
  color: #e2e8f0;
}
.ft-fab {
  position: fixed;
  bottom: 20px;
  right: 20px;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: linear-gradient(135deg, #6366f1, #4f46e5);
  color: white;
  border: none;
  cursor: pointer;
  box-shadow: 0 4px 15px rgba(99, 102, 241, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: bold;
  font-size: 16px;
  z-index: 9999;
  transition: all 0.3s;
}
.ft-fab:hover {
  transform: scale(1.1);
  box-shadow: 0 6px 20px rgba(99, 102, 241, 0.5);
}
.ft-fab-menu {
  position: fixed;
  bottom: 80px;
  right: 20px;
  background: linear-gradient(135deg, #1e293b, #0f172a);
  border-radius: 12px;
  padding: 8px;
  box-shadow: 0 4px 20px rgba(0,0,0,0.3);
  z-index: 9999;
  display: none;
  min-width: 180px;
  border: 1px solid rgba(255,255,255,0.1);
}
.ft-fab-menu.show { display: block; }
.ft-fab-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  color: #e2e8f0;
  cursor: pointer;
  border-radius: 8px;
  font-size: 13px;
  transition: background 0.2s;
}
.ft-fab-item:hover {
  background: rgba(99, 102, 241, 0.2);
}
.ft-fab-item-icon {
  width: 20px;
  text-align: center;
}
.ft-status {
  position: fixed;
  top: 10px;
  right: 10px;
  padding: 6px 12px;
  border-radius: 20px;
  font-size: 11px;
  font-weight: 500;
  z-index: 9999;
  display: flex;
  align-items: center;
  gap: 6px;
}
.ft-status-connected {
  background: rgba(16, 185, 129, 0.2);
  color: #10b981;
  border: 1px solid rgba(16, 185, 129, 0.3);
}
.ft-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #10b981;
  animation: ft-pulse 2s infinite;
}
`

// Initialize
async function init() {
  console.log('[FastTrade] Initializing Zerodha overlay...')
  
  // Debug: Show alert to confirm script is running
  console.log('[FastTrade] Script loaded on:', window.location.href)
  
  // Inject styles
  const style = document.createElement('style')
  style.textContent = STYLES
  document.head.appendChild(style)
  
  // Wait for body to be ready
  if (!document.body) {
    console.log('[FastTrade] Waiting for body...')
    await new Promise(r => setTimeout(r, 1000))
  }
  
  // Load config from storage
  const stored = await chrome.storage.local.get(['host', 'token', 'overlayEnabled'])
  config.host = stored.host || 'https://unalliterative-tiera-aeroscopically.ngrok-free.dev'
  config.token = stored.token || ''
  overlayEnabled = stored.overlayEnabled !== false
  
  // Always add UI elements (even without token)
  addStatusIndicator(!config.token)
  addFAB()
  
  if (!config.token) {
    console.log('[FastTrade] No token configured - configure in extension popup')
    return
  }
  
  // Initial data fetch
  await fetchAllData()
  
  // Start observing DOM changes
  observeDOM()
  
  // Refresh data periodically
  setInterval(fetchAllData, 60000)
  
  console.log('[FastTrade] Overlay initialized')
}

// Fetch all FastTrade data
async function fetchAllData() {
  if (!config.token || !overlayEnabled) return
  
  try {
    const symbols = extractSymbolsFromPage()
    for (const symbol of symbols.slice(0, 10)) {
      try {
        const res = await fetchAPI(`/ai-analysis/history/${symbol}`)
        if (res.decisions?.length > 0) {
          const latest = res.decisions[0]
          data.aiDecisions.set(symbol, {
            action: latest.action,
            confidence: latest.confidence,
            rationale: latest.rationale,
          })
        }
      } catch (e) { /* ignore */ }
    }
    
    try {
      const scanRes = await fetchAPI('/condition-scanner/strategies')
      if (scanRes.strategies) {
        for (const s of scanRes.strategies.filter((x: any) => x.is_active)) {
          data.scannerSignals.set(s.symbol, {
            strategy: s.name,
            signal: s.last_signal || 'ACTIVE',
          })
        }
      }
    } catch (e) { /* ignore */ }
    
    try {
      const alertRes = await fetchAPI('/alerts/list')
      if (alertRes.alerts) {
        for (const a of alertRes.alerts.filter((x: any) => x.is_enabled)) {
          data.alerts.set(a.ticker, {
            price: a.condition.price,
            operator: a.condition.operator,
          })
        }
      }
    } catch (e) { /* ignore */ }
    
    applyOverlays()
  } catch (e) {
    console.error('[FastTrade] Error fetching data:', e)
  }
}

// API helper
async function fetchAPI(endpoint: string) {
  const res = await fetch(`${config.host}${endpoint}`, {
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${config.token}`,
      'ngrok-skip-browser-warning': 'true',
    },
  })
  if (!res.ok) throw new Error(`API ${res.status}`)
  return res.json()
}

// Extract symbols from Kite page
function extractSymbolsFromPage(): string[] {
  const symbols = new Set<string>()
  
  document.querySelectorAll('.instrument-name, .tradingsymbol, [data-tradingsymbol]').forEach(el => {
    const sym = el.textContent?.trim() || el.getAttribute('data-tradingsymbol')
    if (sym && sym.length > 1 && sym.length < 20) {
      symbols.add(sym.toUpperCase().replace(/\s+/g, ''))
    }
  })
  
  document.querySelectorAll('.holdings .instrument, .positions .instrument').forEach(el => {
    const sym = el.textContent?.trim()
    if (sym) symbols.add(sym.toUpperCase())
  })
  
  return Array.from(symbols)
}

// Apply overlays to page
function applyOverlays() {
  if (!overlayEnabled) return
  
  document.querySelectorAll('.instruments .instrument').forEach(row => {
    const nameEl = row.querySelector('.tradingsymbol, .nice-name')
    if (!nameEl) return
    
    const symbol = nameEl.textContent?.trim().toUpperCase() || ''
    if (!symbol) return
    
    row.querySelectorAll('.ft-badge').forEach(b => b.remove())
    
    const ai = data.aiDecisions.get(symbol)
    if (ai) {
      const badge = createBadge(ai.action, ai.confidence, ai.rationale)
      nameEl.parentElement?.appendChild(badge)
    }
    
    const scanner = data.scannerSignals.get(symbol)
    if (scanner) {
      const badge = document.createElement('span')
      badge.className = 'ft-badge ft-badge-scanner'
      badge.innerHTML = `⚡ ${scanner.strategy.slice(0, 10)}`
      badge.title = `Scanner: ${scanner.strategy}`
      nameEl.parentElement?.appendChild(badge)
    }
    
    const alert = data.alerts.get(symbol)
    if (alert) {
      const badge = document.createElement('span')
      badge.className = 'ft-badge ft-badge-alert'
      badge.innerHTML = `🔔 ${alert.operator} ₹${alert.price}`
      nameEl.parentElement?.appendChild(badge)
    }
  })
  
  document.querySelectorAll('.holdings-table tr, .positions-table tr').forEach(row => {
    const cells = row.querySelectorAll('td')
    if (cells.length < 2) return
    
    const symbolCell = cells[0]
    const symbol = symbolCell.textContent?.trim().toUpperCase().split('\n')[0] || ''
    if (!symbol) return
    
    symbolCell.querySelectorAll('.ft-badge').forEach(b => b.remove())
    
    const ai = data.aiDecisions.get(symbol)
    if (ai) {
      const badge = createBadge(ai.action, ai.confidence, ai.rationale)
      symbolCell.appendChild(badge)
    }
  })
}

// Create AI badge element
function createBadge(action: string, confidence: number, rationale: string): HTMLElement {
  const badge = document.createElement('span')
  const actionLower = action.toLowerCase()
  
  let className = 'ft-badge-hold'
  let icon = '⏸'
  if (actionLower.includes('buy') || actionLower.includes('bullish')) {
    className = 'ft-badge-buy'
    icon = '▲'
  } else if (actionLower.includes('sell') || actionLower.includes('bearish')) {
    className = 'ft-badge-sell'
    icon = '▼'
  }
  
  badge.className = `ft-badge ${className}`
  badge.innerHTML = `${icon} ${action.slice(0, 4)} ${confidence}%`
  
  badge.addEventListener('mouseenter', (e) => showTooltip(e, action, confidence, rationale))
  badge.addEventListener('mouseleave', hideTooltip)
  
  return badge
}

// Tooltip management
let tooltipEl: HTMLElement | null = null

function showTooltip(e: MouseEvent, action: string, confidence: number, rationale: string) {
  hideTooltip()
  
  tooltipEl = document.createElement('div')
  tooltipEl.className = 'ft-tooltip'
  tooltipEl.innerHTML = `
    <div class="ft-tooltip-title">FastTrade AI: ${action} (${confidence}%)</div>
    <div class="ft-tooltip-text">${rationale.slice(0, 200)}${rationale.length > 200 ? '...' : ''}</div>
  `
  
  document.body.appendChild(tooltipEl)
  
  const rect = (e.target as HTMLElement).getBoundingClientRect()
  tooltipEl.style.left = `${rect.left}px`
  tooltipEl.style.top = `${rect.bottom + 8}px`
}

function hideTooltip() {
  if (tooltipEl) {
    tooltipEl.remove()
    tooltipEl = null
  }
}

// Status indicator
function addStatusIndicator(noToken = false) {
  const status = document.createElement('div')
  status.className = 'ft-status ' + (noToken ? '' : 'ft-status-connected')
  status.style.cssText = noToken ? 'background: rgba(239,68,68,0.2); color: #ef4444; border: 1px solid rgba(239,68,68,0.3);' : ''
  status.innerHTML = noToken 
    ? `<span style="color:#ef4444">⚠</span> FastTrade (No Token)`
    : `<span class="ft-status-dot"></span> FastTrade`
  document.body.appendChild(status)
}

// Floating Action Button
function addFAB() {
  const fab = document.createElement('button')
  fab.className = 'ft-fab'
  fab.innerHTML = 'FT'
  fab.title = 'FastTrade Actions'
  
  const menu = document.createElement('div')
  menu.className = 'ft-fab-menu'
  menu.innerHTML = `
    <div class="ft-fab-item" data-action="refresh">
      <span class="ft-fab-item-icon">🔄</span> Refresh Data
    </div>
    <div class="ft-fab-item" data-action="analyze">
      <span class="ft-fab-item-icon">🤖</span> AI Analysis
    </div>
    <div class="ft-fab-item" data-action="scanner">
      <span class="ft-fab-item-icon">📡</span> View Scanner
    </div>
    <div class="ft-fab-item" data-action="toggle">
      <span class="ft-fab-item-icon">👁</span> Toggle Overlay
    </div>
    <div class="ft-fab-item" data-action="dashboard">
      <span class="ft-fab-item-icon">📊</span> Open Dashboard
    </div>
  `
  
  fab.addEventListener('click', () => {
    menu.classList.toggle('show')
  })
  
  menu.addEventListener('click', async (e) => {
    const item = (e.target as HTMLElement).closest('.ft-fab-item')
    if (!item) return
    
    const action = item.getAttribute('data-action')
    menu.classList.remove('show')
    
    switch (action) {
      case 'refresh':
        await fetchAllData()
        break
      case 'analyze':
        const symbols = extractSymbolsFromPage()
        if (symbols.length > 0) {
          window.open(`${config.host}/ai-analysis?symbol=${symbols[0]}`, '_blank')
        }
        break
      case 'scanner':
        window.open(`${config.host}/scanner`, '_blank')
        break
      case 'toggle':
        overlayEnabled = !overlayEnabled
        chrome.storage.local.set({ overlayEnabled })
        if (overlayEnabled) {
          applyOverlays()
        } else {
          document.querySelectorAll('.ft-badge').forEach(b => b.remove())
        }
        break
      case 'dashboard':
        window.open(config.host, '_blank')
        break
    }
  })
  
  document.body.appendChild(fab)
  document.body.appendChild(menu)
  
  document.addEventListener('click', (e) => {
    if (!fab.contains(e.target as Node) && !menu.contains(e.target as Node)) {
      menu.classList.remove('show')
    }
  })
}

// Observe DOM for dynamic content
function observeDOM() {
  const observer = new MutationObserver((mutations) => {
    let shouldUpdate = false
    for (const m of mutations) {
      if (m.addedNodes.length > 0) {
        shouldUpdate = true
        break
      }
    }
    if (shouldUpdate) {
      clearTimeout((window as any).__ftDebounce)
      ;(window as any).__ftDebounce = setTimeout(applyOverlays, 500)
    }
  })
  
  observer.observe(document.body, {
    childList: true,
    subtree: true,
  })
}

// Listen for messages from popup/background
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === 'FT_REFRESH') {
    fetchAllData().then(() => sendResponse({ ok: true }))
    return true
  }
  if (msg.type === 'FT_TOGGLE') {
    overlayEnabled = msg.enabled
    if (overlayEnabled) applyOverlays()
    else document.querySelectorAll('.ft-badge').forEach(b => b.remove())
    sendResponse({ ok: true })
    return true
  }
})

// Start
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init)
} else {
  init()
}
