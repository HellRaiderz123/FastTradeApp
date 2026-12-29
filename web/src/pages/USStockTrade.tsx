import { useEffect, useMemo, useState } from 'react';
import { Activity, Briefcase, CircleDollarSign, Globe2, RefreshCw, Search, ShieldAlert, UserRound, WalletCards, X } from 'lucide-react';
import { authTokenStore, usStockAPI } from '../lib/api';
import { useToast } from '../components/Toast';

interface Instrument {
  security_id: string;
  symbol: string;
  name: string;
  exchange: string;
  instrument_type: string;
  currency: string;
  is_fractionable: string;
  ext_hours_eligible: string;
  is_tradable: string;
}

interface Quote {
  symbol?: string;
  live_price?: number;
  day_change?: number;
  day_change_percentage?: number;
  day_open?: number;
  day_high?: number;
  day_low?: number;
  prev_close?: number;
  bid_price?: number;
  ask_price?: number;
  volume?: number;
  session?: string;
  currency?: string;
}

export default function USStockTrade() {
  const { showToast } = useToast();
  const [search, setSearch] = useState('');
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [selected, setSelected] = useState<Instrument | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [status, setStatus] = useState<any>(null);
  const [statusError, setStatusError] = useState('');
  const [orders, setOrders] = useState<any[]>([]);
  const [ordersError, setOrdersError] = useState('');
  const [profile, setProfile] = useState<any>(null);
  const [profileError, setProfileError] = useState('');
  const [wallet, setWallet] = useState<any>(null);
  const [walletError, setWalletError] = useState('');
  const [portfolio, setPortfolio] = useState<any[]>([]);
  const [portfolioError, setPortfolioError] = useState('');
  const [portfolioLoaded, setPortfolioLoaded] = useState(false);
  const [portfolioQuotes, setPortfolioQuotes] = useState<Record<string, any>>({});
  const [selectedOrder, setSelectedOrder] = useState<any>(null);
  const [tick, setTick] = useState<any>(null);
  const [txnType, setTxnType] = useState<'BUY' | 'SELL'>('BUY');
  const [orderType, setOrderType] = useState<'MARKET' | 'LIMIT'>('MARKET');
  const [entryMode, setEntryMode] = useState<'quantity' | 'amount'>('quantity');
  const [quantity, setQuantity] = useState('1');
  const [amount, setAmount] = useState('100');
  const [price, setPrice] = useState('');
  const [validity, setValidity] = useState<'DAY' | 'GTC'>('DAY');
  const [extendedHours, setExtendedHours] = useState(false);
  const [remarks, setRemarks] = useState('FastTrade US');
  const [stopLoss, setStopLoss] = useState('');
  const [target, setTarget] = useState('');
  const [loading, setLoading] = useState(false);

  const getErrorText = (error: any) => {
    const detail = error?.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (detail?.message) return detail.message;
    if (detail?.error?.message) return detail.error.message;
    const apiError = error?.response?.data?.error;
    if (typeof apiError === 'string') return apiError;
    if (apiError?.message) return apiError.message;
    return error?.message || 'Unknown API error';
  };

  const loadStatus = async () => {
    try {
      const res = await usStockAPI.status();
      setStatus(res.data?.data || null);
      setStatusError('');
    } catch (error: any) {
      const message = getErrorText(error);
      setStatusError(message);
      showToast('error', 'US market status unavailable', message);
    }
  };

  const loadOrders = async () => {
    try {
      const res = await usStockAPI.orders({ status: 'all', limit: 10 });
      setOrders(res.data?.data?.orders || res.data?.data || []);
      setOrdersError('');
    } catch (error: any) {
      const message = getErrorText(error);
      setOrdersError(message);
      showToast('error', 'Order book unavailable', message);
    }
  };

  const loadAccount = async () => {
    setProfileError('');
    setWalletError('');
    setPortfolioError('');
    setPortfolioLoaded(false);

    usStockAPI.profile()
      .then((res) => setProfile(res.data?.data || null))
      .catch((error: any) => {
        const message = getErrorText(error);
        setProfileError(message);
        showToast('error', 'US profile unavailable', message);
      });

    usStockAPI.wallet()
      .then((res) => setWallet(res.data?.data?.wallets?.[0] || null))
      .catch((error: any) => {
        const message = getErrorText(error);
        setWalletError(message);
        showToast('error', 'USD wallet unavailable', message);
      });

    usStockAPI.portfolio({ is_active: true, limit: 10 })
      .then(async (res) => {
        const holdings = res.data?.data?.holdings || [];
        setPortfolio(holdings);
        setPortfolioLoaded(true);
        if (holdings.length) {
          const ids = holdings.map((h: any) => h.security_id).filter(Boolean);
          const quoteRes = await usStockAPI.quotes('full', ids);
          setPortfolioQuotes(quoteRes.data?.data || {});
        }
      })
      .catch((error: any) => {
        const message = getErrorText(error);
        setPortfolioError(message);
        setPortfolioLoaded(true);
        showToast('error', 'US holdings unavailable', message);
      });
  };

  useEffect(() => {
    loadStatus();
    loadOrders();
    loadAccount();
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(async () => {
      if (!search.trim()) {
        setInstruments([]);
        return;
      }
      try {
        const res = await usStockAPI.searchInstruments(search.trim(), 30);
        setInstruments(res.data?.data || []);
      } catch (error: any) {
        showToast('error', 'Instrument search failed', getErrorText(error));
      }
    }, 350);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (!selected) {
      setQuote(null);
      return;
    }
    usStockAPI.quote(selected.security_id)
      .then((res) => setQuote(res.data?.data || null))
      .catch((error: any) => showToast('error', 'Quote unavailable', getErrorText(error)));
  }, [selected]);

  useEffect(() => {
    if (!selected) {
      setTick(null);
      return;
    }
    const base = (import.meta as any).env?.VITE_API_BASE || '/api';
    let wsBase = '';
    if (/^https?:\/\//i.test(base)) {
      wsBase = base.replace(/^http/i, (m: string) => m.toLowerCase() === 'https' ? 'wss' : 'ws');
    } else {
      wsBase = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${base}`;
    }
    const token = authTokenStore.get();
    const ws = new WebSocket(`${wsBase}/us-stocks/ws/${selected.security_id}?token=${encodeURIComponent(token)}`);
    ws.onmessage = (event) => {
      try {
        const message = JSON.parse(event.data);
        if (message.mode === 'full' && message.data) {
          setTick(message);
          setQuote((prev) => ({ ...(prev || {}), live_price: message.data.ltp, volume: message.data.volume, session: prev?.session }));
        }
      } catch {
        // Ignore malformed upstream tick.
      }
    };
    ws.onerror = () => showToast('error', 'Live tick stream unavailable', 'The INDMoney WebSocket could not be connected.');
    return () => ws.close();
  }, [selected]);

  const estimatedValue = useMemo(() => {
    const live = Number(quote?.live_price || 0);
    const q = Number(quantity || 0);
    return live > 0 && q > 0 ? live * q : 0;
  }, [quote, quantity]);

  const orderAvailability = useMemo(() => {
    const session = String(status?.session || '').toUpperCase();
    if (!session) return { canPlace: false, reason: 'US market status unavailable. A live order is blocked for safety.' };
    if (session === 'CLOSED') return { canPlace: false, reason: 'US market is closed. Live orders are blocked.' };
    if (session === 'REGULAR') return { canPlace: true, reason: '' };
    if (session === 'PRE' || session === 'POST') {
      if (orderType === 'MARKET') return { canPlace: false, reason: 'MARKET quantity buys are unavailable outside regular hours.' };
      if (!extendedHours) return { canPlace: false, reason: 'PRE/POST orders require LIMIT + extended_hours.' };
      return { canPlace: true, reason: '' };
    }
    return { canPlace: false, reason: 'US market session is unknown. A live order is blocked for safety.' };
  }, [status, orderType, extendedHours]);

  const placeOrder = async () => {
    if (!selected) {
      showToast('warning', 'Select a US stock or ETF');
      return;
    }
    const payload: any = {
      security_id: selected.security_id,
      txn_type: txnType,
      order_type: orderType,
      validity,
      extended_hours: extendedHours,
      remarks,
    };
    if (entryMode === 'quantity') payload.quantity = Number(quantity);
    else payload.amount = Number(amount);
    if (orderType === 'LIMIT') payload.price = Number(price);
    if (stopLoss) payload.sl_trigger_price = Number(stopLoss);
    if (target) payload.tgt_limit_price = Number(target);

    const action = txnType === 'BUY' ? 'BUY' : 'SELL';
    const size = entryMode === 'quantity' ? `${quantity} shares` : `$${amount}`;
    if (!window.confirm(`Place LIVE ${action} order for ${selected.symbol}: ${size}?\n\nThis sends a real order to your INDmoney US account.`)) return;

    setLoading(true);
    try {
      const res = await usStockAPI.placeOrder(payload);
      const data = res.data?.data || res.data;
      showToast('success', 'US stock order accepted', `Order ID: ${data?.order_id || 'N/A'} — ${data?.order_status || 'ACCEPTED'}`);
      await loadOrders();
    } catch (error: any) {
      showToast('error', 'Order failed', getErrorText(error));
    } finally {
      setLoading(false);
    }
  };

  const cancelOrder = async (orderId: string) => {
    if (!window.confirm(`Cancel US stock order ${orderId}?`)) return;
    try {
      await usStockAPI.cancel(orderId);
      showToast('success', 'Cancel request accepted', `Order ${orderId}`);
      await loadOrders();
    } catch (error: any) {
      showToast('error', 'Cancel failed', getErrorText(error));
    }
  };

  const viewOrder = async (orderId: string) => {
    try {
      const res = await usStockAPI.order(orderId);
      setSelectedOrder(res.data?.data || res.data);
    } catch (error: any) {
      showToast('error', 'Order details unavailable', getErrorText(error));
    }
  };

  return (
    <div className="space-y-6">
      <div className="relative overflow-hidden rounded-2xl border border-blue-500/20 bg-gradient-to-r from-slate-950 via-blue-950/80 to-slate-950 p-6 shadow-xl">
        <div className="absolute -right-24 -top-24 h-56 w-56 rounded-full bg-blue-500/10 blur-3xl" />
        <div className="relative flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-blue-300"><Globe2 className="h-4 w-4" /> Global Stocks</div>
            <h1 className="text-3xl font-bold text-white">US Stock Trade</h1>
            <p className="mt-2 max-w-2xl text-sm text-slate-300">Live US stocks and ETFs through your INDmoney Global Stocks account.</p>
          </div>
          <div className="min-w-[210px] rounded-xl border border-white/10 bg-black/20 p-4 backdrop-blur">
            <div className="flex items-center gap-2">
              <span className={`h-2.5 w-2.5 rounded-full ${statusError ? 'bg-red-400' : status?.is_open ? 'bg-emerald-400 animate-pulse' : 'bg-amber-400'}`} />
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">{statusError ? 'Status error' : status?.session || 'Status unknown'}</span>
            </div>
            <p className="mt-2 text-sm font-medium text-white">{statusError || (status?.is_open ? 'US market open' : 'US market closed')}</p>
            <p className="mt-1 text-xs text-slate-400">INDmoney Global Stocks</p>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-amber-500/30 bg-gradient-to-r from-amber-500/10 to-orange-500/5 p-4 text-sm flex gap-3">
        <ShieldAlert className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
        <span className="text-amber-100/90">Every order placed here is a <strong>live order</strong> on your INDmoney US stocks account. Confirm the symbol, side, size and price before submitting.</span>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <div className="space-y-4">
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <label className="text-sm font-semibold">Search US stock / ETF</label>
            <div className="relative mt-2">
              <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="AAPL, MSFT, VTI..." className="w-full rounded-lg border border-border bg-background pl-9 pr-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/40" />
            </div>
            {instruments.length > 0 && (
              <div className="mt-3 max-h-60 overflow-auto rounded-lg border border-border shadow-lg">
                {instruments.filter((row) => row.is_tradable !== 'false').map((row) => (
                  <button key={row.security_id} onClick={() => { setSelected(row); setSearch(row.symbol); setInstruments([]); }} className="w-full text-left px-4 py-3 border-b border-border hover:bg-accent transition-colors">
                    <span className="font-semibold text-foreground">{row.symbol}</span> <span className="text-xs text-muted-foreground">{row.name}</span>
                    <span className="float-right text-xs text-muted-foreground">{row.exchange} · {row.instrument_type}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {selected && (
            <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
              <div className="flex items-start justify-between">
                <div><div className="flex items-center gap-2"><h2 className="text-2xl font-bold">{selected.symbol}</h2>{tick && <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-400">Live tick</span>}</div><p className="text-sm text-muted-foreground">{selected.name}</p></div>
                <button onClick={() => setSelected(null)} className="text-muted-foreground"><X className="h-4 w-4" /></button>
              </div>
              {quote ? (
                <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="rounded-lg bg-muted/40 p-3"><p className="text-xs text-muted-foreground">Last price</p><p className="mt-1 text-xl font-bold">${Number(quote.live_price || 0).toFixed(2)}</p></div>
                  <div className="rounded-lg bg-muted/40 p-3"><p className="text-xs text-muted-foreground">Day change</p><p className={`mt-1 font-semibold ${Number(quote.day_change || 0) >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>{Number(quote.day_change || 0).toFixed(2)} ({Number(quote.day_change_percentage || 0).toFixed(2)}%)</p></div>
                  <div className="rounded-lg bg-muted/40 p-3"><p className="text-xs text-muted-foreground">Bid / Ask</p><p className="mt-1 font-semibold">${Number(quote.bid_price || 0).toFixed(2)} / ${Number(quote.ask_price || 0).toFixed(2)}</p></div>
                  <div className="rounded-lg bg-muted/40 p-3"><p className="text-xs text-muted-foreground">Session</p><p className="mt-1 font-semibold">{quote.session || 'N/A'}</p></div>
                </div>
              ) : <p className="mt-4 text-sm text-muted-foreground">Loading quote...</p>}
              <p className="mt-3 text-xs text-muted-foreground">Security ID: {selected.security_id} · Fractional: {selected.is_fractionable === 'true' ? 'Yes' : 'No'} · Extended hours: {selected.ext_hours_eligible === 'true' ? 'Yes' : 'No'}</p>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-border bg-card p-5 h-fit shadow-sm">
          <div className="flex items-center justify-between"><h2 className="font-semibold text-lg">Place one trade</h2><CircleDollarSign className="h-5 w-5 text-blue-400" /></div>
          <div className="mt-5 grid grid-cols-2 gap-2 rounded-xl bg-muted/40 p-1">
            <button onClick={() => setTxnType('BUY')} className={`rounded-lg py-2.5 text-sm font-semibold transition-all ${txnType === 'BUY' ? 'bg-emerald-500 text-white shadow-lg shadow-emerald-500/20' : 'text-muted-foreground hover:text-foreground'}`}>BUY</button>
            <button onClick={() => setTxnType('SELL')} className={`rounded-lg py-2.5 text-sm font-semibold transition-all ${txnType === 'SELL' ? 'bg-red-500 text-white shadow-lg shadow-red-500/20' : 'text-muted-foreground hover:text-foreground'}`}>SELL</button>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 rounded-xl bg-muted/40 p-1">
            <button onClick={() => setOrderType('MARKET')} className={`rounded-lg py-2 text-sm font-medium ${orderType === 'MARKET' ? 'bg-background text-primary shadow-sm' : 'text-muted-foreground'}`}>MARKET</button>
            <button onClick={() => setOrderType('LIMIT')} className={`rounded-lg py-2 text-sm font-medium ${orderType === 'LIMIT' ? 'bg-background text-primary shadow-sm' : 'text-muted-foreground'}`}>LIMIT</button>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 rounded-xl bg-muted/40 p-1">
            <button onClick={() => setEntryMode('quantity')} className={`rounded-lg py-2 text-sm font-medium ${entryMode === 'quantity' ? 'bg-background text-primary shadow-sm' : 'text-muted-foreground'}`}>SHARES</button>
            <button onClick={() => setEntryMode('amount')} disabled={orderType !== 'MARKET'} className={`rounded-lg py-2 text-sm font-medium disabled:opacity-40 ${entryMode === 'amount' ? 'bg-background text-primary shadow-sm' : 'text-muted-foreground'}`}>USD AMOUNT</button>
          </div>
          {entryMode === 'quantity' ? (
            <label className="block mt-4 text-sm font-medium">Quantity<input type="number" min="0.000001" step="0.000001" value={quantity} onChange={(e) => setQuantity(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500/40" /></label>
          ) : (
            <label className="block mt-4 text-sm font-medium">USD amount<input type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500/40" /></label>
          )}
          {orderType === 'LIMIT' && <label className="block mt-4 text-sm font-medium">Limit price<input type="number" min="0.01" step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500/40" /></label>}
          {orderType === 'MARKET' && (
            <div className="grid grid-cols-2 gap-2 mt-3">
              <label className="text-sm font-medium">Stop trigger<input type="number" min="0.01" step="0.01" value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5" /></label>
              <label className="text-sm font-medium">Target limit<input type="number" min="0.01" step="0.01" value={target} onChange={(e) => setTarget(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5" /></label>
            </div>
          )}
          <label className="block mt-4 text-sm font-medium">Validity<select value={validity} onChange={(e) => setValidity(e.target.value as 'DAY' | 'GTC')} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5"><option value="DAY">DAY</option><option value="GTC">GTC</option></select></label>
          <label className="flex items-center gap-2 mt-3 text-sm"><input type="checkbox" checked={extendedHours} onChange={(e) => setExtendedHours(e.target.checked)} disabled={orderType !== 'LIMIT' || validity !== 'DAY'} /> Extended hours (LIMIT + DAY)</label>
          <label className="block mt-4 text-sm font-medium">Remarks<input value={remarks} maxLength={100} onChange={(e) => setRemarks(e.target.value)} className="mt-1.5 w-full rounded-lg border border-border bg-background px-3 py-2.5" /></label>
          {entryMode === 'quantity' && estimatedValue > 0 && <p className="mt-3 text-xs text-muted-foreground">Estimated value at live price: ${estimatedValue.toFixed(2)}</p>}
          <button onClick={placeOrder} disabled={loading || !selected || !orderAvailability.canPlace} className="mt-5 w-full rounded-xl bg-gradient-to-r from-blue-600 to-violet-600 py-3 text-sm font-semibold text-white shadow-lg shadow-blue-500/20 transition-all hover:from-blue-500 hover:to-violet-500 disabled:opacity-40">{loading ? 'Submitting live order...' : `Place LIVE ${txnType}`}</button>
          {orderAvailability.reason && <p className="mt-2 text-xs text-amber-400">{orderAvailability.reason}</p>}
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><UserRound className="h-5 w-5 text-blue-400" /><h2 className="font-semibold">US account profile</h2></div>
            {profile ? <div className="mt-2 text-sm"><p><span className="text-muted-foreground">User ID:</span> {profile.user_id}</p>{profile.accounts?.map((a: any, i: number) => <p key={i}><span className="text-muted-foreground">Account:</span> {a.account_no || 'N/A'} · {a.status}</p>)}</div> : <p className={`mt-2 text-sm ${profileError ? 'text-red-400' : 'text-muted-foreground'}`}>{profileError || 'Loading profile...'}</p>}
          </div>
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><WalletCards className="h-5 w-5 text-emerald-400" /><h2 className="font-semibold">USD wallet</h2></div>
            {wallet ? <div className="mt-2 text-sm"><p><span className="text-muted-foreground">Trading balance:</span> ${Number(wallet.trading_balance || 0).toFixed(2)}</p><p><span className="text-muted-foreground">Blocked:</span> ${Number(wallet.blocked_balance || 0).toFixed(2)}</p><p><span className="text-muted-foreground">Withdrawable:</span> ${Number(wallet.withdrawable_balance || 0).toFixed(2)}</p></div> : <p className={`mt-2 text-sm ${walletError ? 'text-red-400' : 'text-muted-foreground'}`}>{walletError || 'Loading wallet...'}</p>}
          </div>
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><Briefcase className="h-5 w-5 text-violet-400" /><h2 className="font-semibold">Active US holdings</h2></div>
            <p className={`mt-2 text-sm ${portfolioError ? 'text-red-400' : 'text-muted-foreground'}`}>{portfolioError || (portfolioLoaded ? (portfolio.length ? `${portfolio.length} active holding(s)` : 'No active holdings returned.') : 'Loading holdings...')}</p>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
        <div className="flex items-center justify-between"><div className="flex items-center gap-2"><Activity className="h-5 w-5 text-blue-400" /><h2 className="font-semibold">Active US holdings</h2></div><span className="text-xs text-muted-foreground">{portfolio.length} positions</span></div>
        <div className="mt-4 overflow-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-xs uppercase tracking-wider text-muted-foreground"><tr><th className="px-3 py-3 text-left">Symbol</th><th className="px-3 py-3 text-right">Qty</th><th className="px-3 py-3 text-right">Avg price</th><th className="px-3 py-3 text-right">Live price</th><th className="px-3 py-3 text-right">Invested</th><th className="px-3 py-3 text-right">Live value</th><th className="px-3 py-3 text-right">P&L</th></tr></thead>
            <tbody>{portfolio.map((p: any) => {
              const live = Number(portfolioQuotes[p.security_id]?.live_price || 0);
              const qty = Number(p.quantity || 0);
              const invested = Number(p.invested_amount || 0);
              const value = live * qty;
              const pnl = value - invested;
              return <tr key={p.security_id} className="border-t border-border hover:bg-accent/40"><td className="px-3 py-3 font-semibold">{p.symbol}</td><td className="px-3 py-3 text-right">{qty.toFixed(6).replace(/0+$/, '').replace(/\.$/, '')}</td><td className="px-3 py-3 text-right">${Number(p.avg_price || 0).toFixed(2)}</td><td className="px-3 py-3 text-right font-medium">{live ? `$${live.toFixed(2)}` : '—'}</td><td className="px-3 py-3 text-right">${invested.toFixed(2)}</td><td className="px-3 py-3 text-right font-medium">${value.toFixed(2)}</td><td className={`px-3 py-3 text-right font-semibold ${pnl >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>{pnl >= 0 ? '+' : ''}${pnl.toFixed(2)}</td></tr>;
            })}</tbody>
          </table>
          {!portfolio.length && <p className="p-4 text-sm text-muted-foreground">{portfolioError || 'No active holdings returned.'}</p>}
        </div>
      </div>

      <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
        <div className="flex items-center justify-between"><h2 className="font-semibold">Today’s US stock orders</h2><button onClick={loadOrders} className="flex items-center gap-1 text-sm text-primary"><RefreshCw className="h-3.5 w-3.5" /> Refresh</button></div>
        <div className="mt-4 overflow-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-xs uppercase tracking-wider text-muted-foreground"><tr className="text-left"><th className="px-3 py-3">Order</th><th>Symbol</th><th>Side</th><th>Type</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{orders.map((o, i) => {
              const id = o.order_id || o.id || String(i);
              const open = ['ACCEPTED', 'OPEN', 'PENDING', 'PARTIALLY_FILLED'].includes(String(o.order_status || o.status || '').toUpperCase());
              return <tr key={id} className="border-t border-border hover:bg-accent/40"><td className="px-3 py-3"><button onClick={() => viewOrder(String(id))} className="font-medium text-primary">{id}</button></td><td>{o.symbol || o.trading_symbol || o.security_id}</td><td>{o.txn_type || o.transaction_type}</td><td>{o.order_type}</td><td>{o.order_status || o.status}</td><td>{open && <button onClick={() => cancelOrder(String(id))} className="font-medium text-red-400">Cancel</button>}</td></tr>;
            })}</tbody>
          </table>
          {orders.length === 0 && <p className={`py-4 text-sm ${ordersError ? 'text-red-400' : 'text-muted-foreground'}`}>{ordersError || 'No orders returned for today.'}</p>}
        </div>
        {selectedOrder && (
          <div className="rounded-lg border border-border bg-card p-4">
            <div className="flex justify-between"><h2 className="font-semibold">Order details</h2><button onClick={() => setSelectedOrder(null)}><X className="h-4 w-4" /></button></div>
            <pre className="mt-3 whitespace-pre-wrap text-xs text-muted-foreground">{JSON.stringify(selectedOrder, null, 2)}</pre>
          </div>
        )}
      </div>
    </div>
  );
}
