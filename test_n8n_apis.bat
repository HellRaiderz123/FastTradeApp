@echo off
setlocal

set HOST=http://100.100.175.107:8000
set USER=admin
set PASS=change_me_now

echo ============================================================
echo  FastTrade N8N Morning Briefing - API Test
echo  Host: %HOST%
echo ============================================================
echo.

:: ── Step 1: Get Auth Token ────────────────────────────────────
echo [1/22] POST /auth/login
for /f "delims=" %%T in ('curl -s -X POST "%HOST%/auth/login" -H "Content-Type: application/json" -d "{\"username\":\"%USER%\",\"password\":\"%PASS%\"}" ^| python -c "import sys,json; print(json.load(sys.stdin).get(\"access_token\",\"\"))"') do set TOKEN=%%T

if "%TOKEN%"=="" (
  echo ERROR: Could not extract token. Check credentials or backend is running.
  pause
  exit /b 1
)
echo Token acquired: %TOKEN:~0,40%...
echo.

:: ── Market Data ───────────────────────────────────────────────
echo [2/22] GET /market/ltp/NIFTY
curl -s "%HOST%/market/ltp/NIFTY" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [3/22] GET /market/ltp/BANKNIFTY
curl -s "%HOST%/market/ltp/BANKNIFTY" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── Sentiment ─────────────────────────────────────────────────
echo [4/22] GET /sentiment/vix
curl -s "%HOST%/sentiment/vix" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [5/22] GET /sentiment/pcr
curl -s "%HOST%/sentiment/pcr" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [6/22] GET /sentiment/overall
curl -s "%HOST%/sentiment/overall" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── FII / DII ─────────────────────────────────────────────────
echo [7/22] GET /fii-dii/latest
curl -s "%HOST%/fii-dii/latest" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── NSE Data ──────────────────────────────────────────────────
echo [8/22] GET /nse/fo-ban
curl -s "%HOST%/nse/fo-ban" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [9/22] GET /nse/ban-history
curl -s "%HOST%/nse/ban-history" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [10/22] GET /nse/block-deals
curl -s "%HOST%/nse/block-deals" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [11/22] GET /nse/corporate-actions
curl -s "%HOST%/nse/corporate-actions" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [12/22] GET /nse/52week
curl -s "%HOST%/nse/52week" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [13/22] GET /nse/announcements
curl -s "%HOST%/nse/announcements" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [14/22] GET /nse/flash-alerts/poll
curl -s "%HOST%/nse/flash-alerts/poll" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── News ──────────────────────────────────────────────────────
echo [15/22] GET /news/feed?limit=15
curl -s "%HOST%/news/feed?limit=15" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [16/22] GET /news/trending
curl -s "%HOST%/news/trending" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [17/22] GET /news/alerts
curl -s "%HOST%/news/alerts" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [18/22] GET /news/nse/live
curl -s "%HOST%/news/nse/live" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── Calendar ──────────────────────────────────────────────────
echo [19/22] GET /calendar/today
curl -s "%HOST%/calendar/today" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [20/22] GET /calendar/earnings?days_ahead=21^&days_back=14
curl -s "%HOST%/calendar/earnings?days_ahead=21&days_back=14" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

:: ── Holdings / Watchlist ──────────────────────────────────────
echo [21/22] GET /watchlists
curl -s "%HOST%/watchlists" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo [22/22] GET /watchlists/2/quotes
curl -s "%HOST%/watchlists/2/quotes" -H "Authorization: Bearer %TOKEN%"
echo.
echo.

echo ============================================================
echo  All 22 tests complete.
echo  Look for:
echo    - "fallback":true  = broker not connected, fake data
echo    - "count":0        = API returned empty, NSE blocked
echo    - "data_source":"error" = service failed
echo    - "news":[]        = RSS feeds unavailable
echo    - "ltp":null       = no broker quote available
echo ============================================================
pause
