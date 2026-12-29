import { useEffect, useMemo, useState } from 'react';
import { Globe2, Search, ShieldAlert, X } from 'lucide-react';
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
  const [orders, setOrders] = useState<any[]>([]);
  const [profile, setProfile] = useState<any>(null);
  const [wallet, setWallet] = useState<any>(null);
  const [portfolio, setPortfolio] = useState<any[]>([]);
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

  const loadStatus = async () => {
    try {
      const res = await usStockAPI.status();
      setStatus(res.data?.data || null);
    } catch (error: any) {
      showToast('error', 'US market status unavailable', error?.response?.data?.detail || error?.message);
    }
  };

  const loadOrders = async () => {
    try {
      const res = await usStockAPI.orders({ status: 'all', limit: 10 });
      setOrders(res.data?.data?.orders || res.data?.data || []);
    } catch (error: any) {
      showToast('error', 'Order book unavailable', error?.response?.data?.detail || error?.message);
    }
  };

  const loadAccount = async () => {
    try {
      const [profileRes, walletRes, portfolioRes] = await Promise.all([
        usStockAPI.profile(),
        usStockAPI.wallet(),
        usStockAPI.portfolio({ is_active: true, limit: 10 }),
      ]);
      setProfile(profileRes.data?.data || null);
      setWallet(walletRes.data?.data?.wallets?.[0] || null);
      const holdings = portfolioRes.data?.data?.holdings || [];
      setPortfolio(holdings);
      if (holdings.length) {
        const ids = holdings.map((h: any) => h.security_id).filter(Boolean);
        const quoteRes = await usStockAPI.quotes('full', ids);
        setPortfolioQuotes(quoteRes.data?.data || {});
      }
    } catch (error: any) {
      showToast('error', 'US account data unavailable', error?.response?.data?.detail || error?.message);
    }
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
        showToast('error', 'Instrument search failed', error?.response?.data?.detail || error?.message);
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
      .catch((error: any) => showToast('error', 'Quote unavailable', error?.response?.data?.detail || error?.message));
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
      showToast('error', 'Order failed', error?.response?.data?.detail || error?.message);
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
      showToast('error', 'Cancel failed', error?.response?.data?.detail || error?.message);
    }
  };

  const viewOrder = async (orderId: string) => {
    try {
      const res = await usStockAPI.order(orderId);
      setSelectedOrder(res.data?.data || res.data);
    } catch (error: any) {
      showToast('error', 'Order details unavailable', error?.response?.data?.detail || error?.message);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2"><Globe2 className="h-6 w-6 text-blue-400" /> US Stock Trade</h1>
          <p className="text-sm text-muted-foreground mt-1">Live US stocks and ETFs through your INDmoney Global Stocks account.</p>
        </div>
        <div className="text-right text-xs">
          <span className={status?.is_open ? 'text-emerald-400' : 'text-amber-400'}>{status?.session || 'STATUS UNKNOWN'}</span>
          <p className="text-muted-foreground">{status?.is_open ? 'US market open' : 'US market closed'}</p>
        </div>
      </div>

      <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm flex gap-2">
        <ShieldAlert className="h-5 w-5 text-amber-400 shrink-0" />
        <span>Every order placed here is a <strong>live order</strong> on your INDmoney US stocks account. Confirm the symbol, side, size and price before submitting.</span>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <div className="space-y-4">
          <div className="rounded-lg border border-border bg-card p-4">
            <label className="text-sm font-medium">Search US stock / ETF</label>
            <div className="relative mt-2">
              <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="AAPL, MSFT, VTI..." className="w-full rounded-md border border-border bg-background pl-9 pr-3 py-2 text-sm" />
            </div>
            {instruments.length > 0 && (
              <div className="mt-2 max-h-52 overflow-auto rounded-md border border-border">
                {instruments.filter((row) => row.is_tradable !== 'false').map((row) => (
                  <button key={row.security_id} onClick={() => { setSelected(row); setSearch(row.symbol); setInstruments([]); }} className="w-full text-left px-3 py-2 border-b border-border hover:bg-accent">
                    <span className="font-semibold">{row.symbol}</span> <span className="text-xs text-muted-foreground">{row.name}</span>
                    <span className="float-right text-xs text-muted-foreground">{row.exchange} · {row.instrument_type}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {selected && (
            <div className="rounded-lg border border-border bg-card p-4">
              <div className="flex items-start justify-between">
                <div><h2 className="text-xl font-bold">{selected.symbol}</h2><p className="text-sm text-muted-foreground">{selected.name}</p></div>
                <button onClick={() => setSelected(null)} className="text-muted-foreground"><X className="h-4 w-4" /></button>
              </div>
              {quote ? (
                <div className="mt-4 grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm">
                  <div><p className="text-muted-foreground">Last {tick ? '• LIVE' : ''}</p><p className="text-lg font-semibold">${Number(quote.live_price || 0).toFixed(2)}</p></div>
                  <div><p className="text-muted-foreground">Day change</p><p className={Number(quote.day_change || 0) >= 0 ? 'text-emerald-400' : 'text-red-400'}>{Number(quote.day_change || 0).toFixed(2)} ({Number(quote.day_change_percentage || 0).toFixed(2)}%)</p></div>
                  <div><p className="text-muted-foreground">Bid / Ask</p><p>${Number(quote.bid_price || 0).toFixed(2)} / ${Number(quote.ask_price || 0).toFixed(2)}</p></div>
                  <div><p className="text-muted-foreground">Session</p><p>{quote.session || 'N/A'}</p></div>
                </div>
              ) : <p className="mt-4 text-sm text-muted-foreground">Loading quote...</p>}
              <p className="mt-3 text-xs text-muted-foreground">Security ID: {selected.security_id} · Fractional: {selected.is_fractionable === 'true' ? 'Yes' : 'No'} · Extended hours: {selected.ext_hours_eligible === 'true' ? 'Yes' : 'No'}</p>
            </div>
          )}
        </div>

        <div className="rounded-lg border border-border bg-card p-4 h-fit">
          <h2 className="font-semibold text-lg">Place one trade</h2>
          <div className="mt-4 grid grid-cols-2 gap-2">
            <button onClick={() => setTxnType('BUY')} className={`rounded-md py-2 ${txnType === 'BUY' ? 'bg-emerald-600 text-white' : 'bg-muted'}`}>BUY</button>
            <button onClick={() => setTxnType('SELL')} className={`rounded-md py-2 ${txnType === 'SELL' ? 'bg-red-600 text-white' : 'bg-muted'}`}>SELL</button>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button onClick={() => setOrderType('MARKET')} className={`rounded-md py-2 text-sm ${orderType === 'MARKET' ? 'border border-primary bg-primary/10' : 'bg-muted'}`}>MARKET</button>
            <button onClick={() => setOrderType('LIMIT')} className={`rounded-md py-2 text-sm ${orderType === 'LIMIT' ? 'border border-primary bg-primary/10' : 'bg-muted'}`}>LIMIT</button>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button onClick={() => setEntryMode('quantity')} className={`rounded-md py-2 text-sm ${entryMode === 'quantity' ? 'border border-primary bg-primary/10' : 'bg-muted'}`}>SHARES</button>
            <button onClick={() => setEntryMode('amount')} disabled={orderType !== 'MARKET'} className={`rounded-md py-2 text-sm disabled:opacity-50 ${entryMode === 'amount' ? 'border border-primary bg-primary/10' : 'bg-muted'}`}>USD AMOUNT</button>
          </div>
          {entryMode === 'quantity' ? (
            <label className="block mt-3 text-sm">Quantity<input type="number" min="0.000001" step="0.000001" value={quantity} onChange={(e) => setQuantity(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>
          ) : (
            <label className="block mt-3 text-sm">USD amount<input type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>
          )}
          {orderType === 'LIMIT' && <label className="block mt-3 text-sm">Limit price<input type="number" min="0.01" step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>}
          {orderType === 'MARKET' && (
            <div className="grid grid-cols-2 gap-2 mt-3">
              <label className="text-sm">Stop trigger<input type="number" min="0.01" step="0.01" value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>
              <label className="text-sm">Target limit<input type="number" min="0.01" step="0.01" value={target} onChange={(e) => setTarget(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>
            </div>
          )}
          <label className="block mt-3 text-sm">Validity<select value={validity} onChange={(e) => setValidity(e.target.value as 'DAY' | 'GTC')} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2"><option value="DAY">DAY</option><option value="GTC">GTC</option></select></label>
          <label className="flex items-center gap-2 mt-3 text-sm"><input type="checkbox" checked={extendedHours} onChange={(e) => setExtendedHours(e.target.checked)} disabled={orderType !== 'LIMIT' || validity !== 'DAY'} /> Extended hours (LIMIT + DAY)</label>
          <label className="block mt-3 text-sm">Remarks<input value={remarks} maxLength={100} onChange={(e) => setRemarks(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2" /></label>
          {entryMode === 'quantity' && estimatedValue > 0 && <p className="mt-3 text-xs text-muted-foreground">Estimated value at live price: ${estimatedValue.toFixed(2)}</p>}
          <button onClick={placeOrder} disabled={loading || !selected} className="mt-4 w-full rounded-md bg-primary py-2.5 text-primary-foreground font-semibold disabled:opacity-50">{loading ? 'Submitting live order...' : `Place LIVE ${txnType}`}</button>
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <div className="rounded-lg border border-border bg-card p-4">
            <h2 className="font-semibold">US account profile</h2>
            {profile ? <div className="mt-2 text-sm"><p><span className="text-muted-foreground">User ID:</span> {profile.user_id}</p>{profile.accounts?.map((a: any, i: number) => <p key={i}><span className="text-muted-foreground">Account:</span> {a.account_no || 'N/A'} · {a.status}</p>)}</div> : <p className="mt-2 text-sm text-muted-foreground">Loading profile...</p>}
          </div>
          <div className="rounded-lg border border-border bg-card p-4">
            <h2 className="font-semibold">USD wallet</h2>
            {wallet ? <div className="mt-2 text-sm"><p><span className="text-muted-foreground">Trading balance:</span> ${Number(wallet.trading_balance || 0).toFixed(2)}</p><p><span className="text-muted-foreground">Blocked:</span> ${Number(wallet.blocked_balance || 0).toFixed(2)}</p><p><span className="text-muted-foreground">Withdrawable:</span> ${Number(wallet.withdrawable_balance || 0).toFixed(2)}</p></div> : <p className="mt-2 text-sm text-muted-foreground">Loading wallet...</p>}
          </div>
          <div className="rounded-lg border border-border bg-card p-4">
            <h2 className="font-semibold">Active US holdings</h2>
            <p className="mt-2 text-sm text-muted-foreground">{portfolio.length ? `${portfolio.length} active holding(s)` : 'No active holdings returned.'}</p>
            {portfolio.slice(0, 5).map((p: any) => {
              const live = Number(portfolioQuotes[p.security_id]?.live_price || 0);
              const value = live * Number(p.quantity || 0);
              const pnl = value - Number(p.invested_amount || 0);
              return <p key={p.security_id} className="text-sm">{p.symbol}: {p.quantity} @ ${Number(p.avg_price || 0).toFixed(2)} · Live ${value.toFixed(2)} · P&L {pnl >= 0 ? '+' : ''}${pnl.toFixed(2)}</p>;
            })}
          </div>
        </div>
      </div>

      <div className="rounded-lg border border-border bg-card p-4">
        <div className="flex items-center justify-between"><h2 className="font-semibold">Today’s US stock orders</h2><button onClick={loadOrders} className="text-sm text-primary">Refresh</button></div>
        <div className="mt-3 overflow-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left text-muted-foreground"><th className="py-2">Order</th><th>Symbol</th><th>Side</th><th>Type</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{orders.map((o, i) => {
              const id = o.order_id || o.id || String(i);
              const open = ['ACCEPTED', 'OPEN', 'PENDING', 'PARTIALLY_FILLED'].includes(String(o.order_status || o.status || '').toUpperCase());
              return <tr key={id} className="border-t border-border"><td className="py-2"><button onClick={() => viewOrder(String(id))} className="text-primary">{id}</button></td><td>{o.symbol || o.trading_symbol || o.security_id}</td><td>{o.txn_type || o.transaction_type}</td><td>{o.order_type}</td><td>{o.order_status || o.status}</td><td>{open && <button onClick={() => cancelOrder(String(id))} className="text-red-400">Cancel</button>}</td></tr>;
            })}</tbody>
          </table>
          {orders.length === 0 && <p className="py-4 text-sm text-muted-foreground">No orders returned for today.</p>}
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
