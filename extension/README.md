# FastTrade Chrome Extension

Quick access to FastTrade watchlists, market data, and scanner alerts from your browser toolbar.

## Features

- **Watchlist**: View live quotes with P&L for your watchlist symbols
- **Quick LTP**: Instant price lookup for any symbol
- **Scanner**: Monitor active scanner strategies with badge count
- **Settings**: Configure API host and authentication token

## Development

```bash
cd extension
npm install
npm run dev
```

This starts Vite in watch mode with hot reload.

## Load in Chrome

1. Run `npm run dev` or `npm run build`
2. Open `chrome://extensions/`
3. Enable "Developer mode" (top right)
4. Click "Load unpacked"
5. Select the `extension/dist` folder

## Build for Production

```bash
npm run build
```

Output will be in `dist/` folder, ready to load as unpacked extension.

## Configuration

1. Click the extension icon
2. Go to Settings tab (⚙️)
3. Enter your FastTrade API host URL
4. Enter your JWT auth token
5. Click Save

## Tech Stack

- React 18 + TypeScript
- Vite + CRXJS (Chrome Extension bundler)
- Tailwind CSS
- Chrome Extension Manifest V3
