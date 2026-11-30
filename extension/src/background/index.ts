import { fetchScannerStrategies, fetchAlerts } from '../api/client'

let lastSignalCount = 0
let lastAlertCount = 0

// Update badge with active scanner count
async function updateBadge() {
  try {
    const { strategies } = await fetchScannerStrategies()
    const active = strategies.filter((s) => s.is_active).length
    chrome.action.setBadgeText({ text: active > 0 ? String(active) : '' })
    chrome.action.setBadgeBackgroundColor({ color: '#22c55e' })
    
    // Check for new signals
    const totalSignals = strategies.reduce((sum, s) => sum + (s.last_signal_count || 0), 0)
    if (totalSignals > lastSignalCount && lastSignalCount > 0) {
      showNotification('Scanner Signal', `${totalSignals - lastSignalCount} new signal(s) detected!`)
    }
    lastSignalCount = totalSignals
  } catch {
    chrome.action.setBadgeText({ text: '' })
  }
}

// Check for triggered alerts
async function checkAlerts() {
  try {
    const alerts = await fetchAlerts()
    const triggered = alerts.filter(a => a.triggered_at).length
    if (triggered > lastAlertCount && lastAlertCount > 0) {
      showNotification('Price Alert', `${triggered - lastAlertCount} alert(s) triggered!`)
    }
    lastAlertCount = triggered
  } catch {
    // silent
  }
}

// Show desktop notification
function showNotification(title: string, message: string) {
  chrome.notifications.create({
    type: 'basic',
    iconUrl: 'icons/icon128.png',
    title: `FastTrade: ${title}`,
    message,
    priority: 2,
  })
}

// Poll every 30 seconds
chrome.alarms.create('updateBadge', { periodInMinutes: 0.5 })
chrome.alarms.create('checkAlerts', { periodInMinutes: 1 })

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'updateBadge') updateBadge()
  if (alarm.name === 'checkAlerts') checkAlerts()
})

// Initial update
updateBadge()
checkAlerts()

export {}
