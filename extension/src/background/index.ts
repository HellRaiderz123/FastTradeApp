import { fetchScannerStrategies } from '../api/client'

// Update badge with active scanner count
async function updateBadge() {
  try {
    const { strategies } = await fetchScannerStrategies()
    const active = strategies.filter((s) => s.is_active).length
    chrome.action.setBadgeText({ text: active > 0 ? String(active) : '' })
    chrome.action.setBadgeBackgroundColor({ color: '#22c55e' })
  } catch {
    chrome.action.setBadgeText({ text: '' })
  }
}

// Poll every 30 seconds
chrome.alarms.create('updateBadge', { periodInMinutes: 0.5 })
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'updateBadge') updateBadge()
})

// Initial update
updateBadge()

export {}
