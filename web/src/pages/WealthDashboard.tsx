import { useEffect, useState, useCallback, useRef } from 'react';
import {
  TrendingUp, RefreshCw, Plus, Target,
  ChevronRight, Brain, Wallet, BarChart3, Eye, EyeOff,
  Building2, Landmark, Globe, Coins, Home, Briefcase,
  PiggyBank, AlertCircle, Info, Loader2,
  ArrowUpRight, ArrowDownRight, Trash2, X, Upload, CalendarDays,
} from 'lucide-react';
import api from '../lib/api';

// ── Types ─────────────────────────────────────────────────────────────────────
interface BreakdownItem { current: number; invested: number; label: string }
interface WealthSummary {
  total_current_value: number; total_invested: number;
  total_gain: number; total_gain_pct: number;
  trading_pnl: number; breakdown: Record<string, BreakdownItem>; as_of: string;
}
interface WealthAsset {
  id: number; asset_type: string; name: string; institution?: string;
  invested_amount: number; current_value: number; gain: number; gain_pct: number;
  currency: string; interest_rate?: number; units?: number; notes?: string;
  is_auto: boolean; last_updated?: string;
}
interface MFFolio {
  id: number; folio_number: string; scheme_name: string; amc?: string;
  category?: string; units: number; avg_nav: number; current_nav: number;
  invested_amount: number; current_value: number; gain: number; gain_pct: number;
  xirr?: number; nav_date?: string;
}
interface AIInsight { type: string; title: string; message: string; priority: string }
interface AIInsightsResponse { insights: AIInsight[]; health_score?: number; health_label?: string }
interface SnapshotPoint { date: string; total_value: number; invested_amount: number }
interface FinanceSummary { total_debit: number; total_credit: number; net: number }
interface SavingsGoal {
  id: number; name: string; target_amount: number; current_amount: number;
  deadline: string; priority: string; progress_percent: number; days_remaining: number;
}
interface SIPScheme {
  scheme_name: string; total_invested: number; sip_count: number;
  last_sip_date: string | null; first_sip_date: string | null; monthly_amount: number;
}
interface SIPSummary { schemes: SIPScheme[]; total_monthly_sip: number; total_sip_invested: number }

// ── Constants ─────────────────────────────────────────────────────────────────
const ASSET_ICONS: Record<string, any> = {
  EQUITY: Briefcase, MF: BarChart3, PPF: PiggyBank, EPF: Building2,
  FD: Landmark, NPS: Coins, US_STOCKS: Globe, GOLD: Coins,
  REAL_ESTATE: Home, CRYPTO: Coins, OTHER: Wallet,
};
const ASSET_COLORS: Record<string, string> = {
  EQUITY: 'text-blue-400 bg-blue-950/40 border-blue-800',
  MF: 'text-violet-400 bg-violet-950/40 border-violet-800',
  PPF: 'text-emerald-400 bg-emerald-950/40 border-emerald-800',
  EPF: 'text-teal-400 bg-teal-950/40 border-teal-800',
  FD: 'text-amber-400 bg-amber-950/40 border-amber-800',
  NPS: 'text-cyan-400 bg-cyan-950/40 border-cyan-800',
  US_STOCKS: 'text-indigo-400 bg-indigo-950/40 border-indigo-800',
  GOLD: 'text-yellow-400 bg-yellow-950/40 border-yellow-800',
  REAL_ESTATE: 'text-orange-400 bg-orange-950/40 border-orange-800',
  CRYPTO: 'text-pink-400 bg-pink-950/40 border-pink-800',
  OTHER: 'text-slate-400 bg-slate-800 border-slate-700',
};
// Bar gradient per asset type
const BAR_COLORS: Record<string, string> = {
  EQUITY: 'from-blue-600 to-blue-400',
  MF: 'from-violet-600 to-violet-400',
  PPF: 'from-emerald-600 to-emerald-400',
  EPF: 'from-teal-600 to-teal-400',
  FD: 'from-amber-600 to-amber-400',
  NPS: 'from-cyan-600 to-cyan-400',
  US_STOCKS: 'from-indigo-600 to-indigo-400',
  GOLD: 'from-yellow-600 to-yellow-400',
  REAL_ESTATE: 'from-orange-600 to-orange-400',
  CRYPTO: 'from-pink-600 to-pink-400',
  OTHER: 'from-slate-600 to-slate-400',
};
const INSIGHT_COLORS: Record<string, string> = {
  high: 'border-red-800 bg-red-950/30 text-red-300',
  medium: 'border-amber-800 bg-amber-950/30 text-amber-300',
  low: 'border-slate-700 bg-slate-800/60 text-slate-300',
};
const INSIGHT_ICONS: Record<string, any> = {
  allocation: BarChart3, goal: Target, tax: Landmark,
  rebalance: RefreshCw, risk: AlertCircle, opportunity: TrendingUp, info: Info,
};
const ASSET_TYPES = ['EQUITY','MF','PPF','EPF','FD','NPS','US_STOCKS','GOLD','REAL_ESTATE','CRYPTO','OTHER'];

// ── Helpers ───────────────────────────────────────────────────────────────────
const fmt = (n: number) => {
  if (Math.abs(n) >= 1e7) return `₹${(n / 1e7).toFixed(1)}Cr`;
  if (Math.abs(n) >= 1e5) return `₹${(n / 1e5).toFixed(2)}L`;
  if (Math.abs(n) >= 1e3) return `₹${(n / 1e3).toFixed(1)}K`;
  return `₹${n.toFixed(0)}`;
};
const pct = (n: number) => `${n >= 0 ? '+' : ''}${n.toFixed(1)}%`;
const gainColor = (n: number) => n >= 0 ? 'text-emerald-400' : 'text-red-400';

// ── Sparkline SVG ─────────────────────────────────────────────────────────────
function Sparkline({ data }: { data: SnapshotPoint[] }) {
  if (data.length < 2) return null;
  const W = 160, H = 40, PAD = 2;
  const vals = data.map(d => d.total_value);
  const min = Math.min(...vals), max = Math.max(...vals);
  const range = max - min || 1;
  const pts = vals.map((v, i) => {
    const x = PAD + (i / (vals.length - 1)) * (W - PAD * 2);
    const y = H - PAD - ((v - min) / range) * (H - PAD * 2);
    return `${x},${y}`;
  }).join(' ');
  const isUp = vals[vals.length - 1] >= vals[0];
  const color = isUp ? '#34d399' : '#f87171';
  return (
    <svg width={W} height={H} className="opacity-80">
      <polyline fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" points={pts} />
    </svg>
  );
}

// ── Add Asset Modal ───────────────────────────────────────────────────────────
function AddAssetModal({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [form, setForm] = useState({
    asset_type: 'PPF', name: '', institution: '',
    invested_amount: '', current_value: '', interest_rate: '', notes: '',
  });
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!form.name || !form.invested_amount) return;
    setSaving(true);
    try {
      await api.post('/wealth/assets', {
        asset_type: form.asset_type, name: form.name,
        institution: form.institution || undefined,
        invested_amount: parseFloat(form.invested_amount),
        current_value: parseFloat(form.current_value || form.invested_amount),
        interest_rate: form.interest_rate ? parseFloat(form.interest_rate) : undefined,
        notes: form.notes || undefined,
      });
      onSaved(); onClose();
    } catch { /* silent */ } finally { setSaving(false); }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-bold text-white">Add Asset</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white"><X className="w-4 h-4" /></button>
        </div>
        <div className="space-y-3">
          <div>
            <label className="text-[11px] text-slate-400 uppercase tracking-wide">Asset Type</label>
            <select value={form.asset_type} onChange={e => setForm(p => ({ ...p, asset_type: e.target.value }))}
              className="w-full mt-1 bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white">
              {ASSET_TYPES.map(t => <option key={t} value={t}>{t.replace('_', ' ')}</option>)}
            </select>
          </div>
          {[
            { key: 'name', label: 'Name', placeholder: 'e.g. SBI PPF Account' },
            { key: 'institution', label: 'Institution (optional)', placeholder: 'e.g. SBI' },
            { key: 'invested_amount', label: 'Amount Invested (₹)', placeholder: '500000', type: 'number' },
            { key: 'current_value', label: 'Current Value (₹)', placeholder: 'Leave blank = same as invested', type: 'number' },
            { key: 'interest_rate', label: 'Interest Rate % (optional)', placeholder: '7.1', type: 'number' },
            { key: 'notes', label: 'Notes (optional)', placeholder: '' },
          ].map(f => (
            <div key={f.key}>
              <label className="text-[11px] text-slate-400 uppercase tracking-wide">{f.label}</label>
              <input type={f.type || 'text'} placeholder={f.placeholder}
                value={(form as any)[f.key]}
                onChange={e => setForm(p => ({ ...p, [f.key]: e.target.value }))}
                className="w-full mt-1 bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-violet-500"
              />
            </div>
          ))}
        </div>
        <div className="flex gap-2 mt-4">
          <button onClick={save} disabled={saving || !form.name || !form.invested_amount}
            className="flex-1 py-2 bg-violet-600 hover:bg-violet-500 disabled:opacity-40 rounded-xl text-sm font-semibold text-white transition">
            {saving ? 'Saving…' : 'Add Asset'}
          </button>
          <button onClick={onClose} className="px-4 py-2 bg-slate-800 border border-slate-700 rounded-xl text-sm text-slate-300 hover:bg-slate-700">Cancel</button>
        </div>
      </div>
    </div>
  );
}

// ── Main Component ────────────────────────────────────────────────────────────
export default function WealthDashboard() {
  const [summary, setSummary] = useState<WealthSummary | null>(null);
  const [assets, setAssets] = useState<WealthAsset[]>([]);
  const [folios, setFolios] = useState<MFFolio[]>([]);
  const [insights, setInsights] = useState<AIInsightsResponse | null>(null);
  const [history, setHistory] = useState<SnapshotPoint[]>([]);
  const [goals, setGoals] = useState<SavingsGoal[]>([]);
  const [sipData, setSipData] = useState<SIPSummary | null>(null);
  const [financeSummary, setFinanceSummary] = useState<FinanceSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [hideValues, setHideValues] = useState(false);
  const [showAddAsset, setShowAddAsset] = useState(false);
  const [showAddSIP, setShowAddSIP] = useState(false);
  const [sipForm, setSipForm] = useState({ scheme_name: '', amount: '', txn_date: new Date().toISOString().slice(0,10), notes: '' });
  const [sipSaving, setSipSaving] = useState(false);
  const [activeTab, setActiveTab] = useState<'overview' | 'assets' | 'mf' | 'goals'>('overview');
  const [refreshing, setRefreshing] = useState(false);
  const [casUploading, setCasUploading] = useState(false);
  const [casResult, setCasResult] = useState<string | null>(null);
  const [casPasswordModal, setCasPasswordModal] = useState<{ file: File } | null>(null);
  const [casPassword, setCasPassword] = useState('');
  const casFileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const [sumRes, assetsRes, foliosRes, histRes, goalsRes, sipRes] = await Promise.allSettled([
        api.get('/wealth/summary'),
        api.get('/wealth/assets'),
        api.get('/wealth/mf/folios'),
        api.get('/wealth/snapshot/history?days=180'),
        api.get('/finance/goals'),
        api.get('/wealth/sip/summary'),
      ]);
      if (sumRes.status === 'fulfilled') setSummary(sumRes.value.data);
      if (assetsRes.status === 'fulfilled') setAssets(assetsRes.value.data);
      if (foliosRes.status === 'fulfilled') setFolios(foliosRes.value.data);
      if (histRes.status === 'fulfilled') setHistory(histRes.value.data);
      if (goalsRes.status === 'fulfilled') setGoals(goalsRes.value.data);
      if (sipRes.status === 'fulfilled') setSipData(sipRes.value.data);

      try {
        const txRes = await api.get('/finance/transactions');
        const txns = txRes.data || [];
        const thisMonth = new Date().toISOString().slice(0, 7);
        const monthly = txns.filter((t: any) => (t.tran_date || '').startsWith(thisMonth));
        const debit = monthly.reduce((s: number, t: any) => s + (t.debit || 0), 0);
        const credit = monthly.reduce((s: number, t: any) => s + (t.credit || 0), 0);
        setFinanceSummary({ total_debit: debit, total_credit: credit, net: credit - debit });
      } catch { /* silent */ }
    } catch { /* silent */ } finally { setLoading(false); }
  }, []);

  // Auto-load insights on mount
  const loadInsights = useCallback(async () => {
    setInsightsLoading(true);
    try {
      const res = await api.get('/wealth/ai/insights');
      setInsights(res.data);
    } catch { /* silent */ } finally { setInsightsLoading(false); }
  }, []);

  useEffect(() => {
    load();
    loadInsights();
  }, [load, loadInsights]);

  const refresh = async () => {
    setRefreshing(true);
    await Promise.allSettled([
      api.post('/wealth/mf/refresh-nav'),
      api.post('/wealth/snapshot/take'),
    ]);
    await load();
    setRefreshing(false);
  };

  const deleteAsset = async (id: number) => {
    await api.delete(`/wealth/assets/${id}`);
    setAssets(p => p.filter(a => a.id !== id));
    load();
  };

  const uploadCAS = async (file: File, pwd: string) => {
    setCasUploading(true); setCasResult(null); setCasPasswordModal(null); setCasPassword('');
    const fd = new FormData();
    fd.append('file', file);
    fd.append('password', pwd.trim());
    try {
      const res = await api.post('/wealth/mf/upload-cas', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      const d = res.data;
      setCasResult(`✓ ${d.folios_upserted} folios, ${d.transactions_added} txns imported`);
      load();
    } catch (err: any) {
      const detail = err?.response?.data?.detail ?? 'Upload failed';
      setCasResult(`✗ ${detail}`);
    } finally { setCasUploading(false); }
  };


  const val = (n: number) => hideValues ? '₹••••' : fmt(n);

  if (loading) return (
    <div className="flex items-center justify-center h-64">
      <Loader2 className="w-6 h-6 animate-spin text-violet-400" />
    </div>
  );

  const totalValue = summary?.total_current_value ?? 0;
  const totalGain = summary?.total_gain ?? 0;
  const totalGainPct = summary?.total_gain_pct ?? 0;
  const breakdown = summary?.breakdown ?? {};

  const allocationItems = Object.entries(breakdown)
    .map(([k, v]) => ({ key: k, label: v.label, value: v.current, pct: totalValue > 0 ? (v.current / totalValue) * 100 : 0 }))
    .sort((a, b) => b.value - a.value);

  return (
    <div className="max-w-7xl mx-auto px-4 py-5 space-y-4">

      {/* ── Hero Card ── */}
      <div className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900 to-violet-950/20 px-5 py-4">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          {/* Left: net worth */}
          <div>
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[11px] uppercase tracking-widest text-slate-500">Total Net Worth</span>
              <button onClick={() => setHideValues(v => !v)} className="text-slate-500 hover:text-slate-300">
                {hideValues ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
            </div>
            <div className="text-3xl font-bold text-white">{val(totalValue)}</div>
            <div className={`flex items-center gap-1.5 mt-1 text-sm ${gainColor(totalGain)}`}>
              {totalGain >= 0 ? <ArrowUpRight className="w-4 h-4" /> : <ArrowDownRight className="w-4 h-4" />}
              <span>{hideValues ? '••••' : fmt(Math.abs(totalGain))}</span>
              <span className="text-slate-500">({pct(totalGainPct)} overall)</span>
            </div>
            {summary?.trading_pnl !== undefined && (
              <div className={`text-xs mt-0.5 ${gainColor(summary.trading_pnl)}`}>
                Trading P&L: {hideValues ? '••••' : fmt(summary.trading_pnl)}
              </div>
            )}
          </div>

          {/* Center: sparkline */}
          <div className="flex flex-col items-center gap-1">
            <Sparkline data={history} />
            {history.length > 1 && (
              <span className="text-[10px] text-slate-600">180d trend</span>
            )}
          </div>

          {/* Right: actions */}
          <div className="flex items-center gap-2">
            <button onClick={refresh} disabled={refreshing}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-700 bg-slate-800 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-40 transition">
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
            <button onClick={() => setShowAddAsset(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-violet-600 hover:bg-violet-500 text-xs text-white font-semibold transition">
              <Plus className="w-3.5 h-3.5" /> Add Asset
            </button>
          </div>
        </div>

        {/* Allocation bars — per-asset color */}
        {allocationItems.length > 0 && (
          <div className="mt-4 space-y-2">
            {allocationItems.map(item => {
              const Icon = ASSET_ICONS[item.key] ?? Wallet;
              const colorClass = ASSET_COLORS[item.key] ?? ASSET_COLORS.OTHER;
              const barColor = BAR_COLORS[item.key] ?? BAR_COLORS.OTHER;
              return (
                <div key={item.key} className="flex items-center gap-3">
                  <div className={`w-6 h-6 rounded-lg border flex items-center justify-center flex-shrink-0 ${colorClass}`}>
                    <Icon className="w-3 h-3" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between mb-0.5">
                      <span className="text-xs text-slate-300">{item.label}</span>
                      <span className="text-xs text-slate-400">{val(item.value)} · {item.pct.toFixed(1)}%</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                      <div className={`h-full rounded-full bg-gradient-to-r ${barColor} transition-all duration-500`}
                        style={{ width: `${Math.min(item.pct, 100)}%` }} />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* ── Tabs ── */}
      <div className="flex gap-1 rounded-xl border border-slate-800 bg-slate-900/60 p-1 w-fit">
        {(['overview', 'assets', 'mf', 'goals'] as const).map(tab => (
          <button key={tab} onClick={() => setActiveTab(tab)}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition capitalize ${
              activeTab === tab ? 'bg-violet-600 text-white' : 'text-slate-400 hover:text-slate-200'}`}>
            {tab === 'mf' ? 'Mutual Funds' : tab.charAt(0).toUpperCase() + tab.slice(1)}
            {tab === 'mf' && folios.length > 0 && (
              <span className="ml-1.5 text-[10px] bg-violet-800 px-1.5 py-0.5 rounded-full">{folios.length}</span>
            )}
          </button>
        ))}
      </div>

      {/* ── Overview Tab ── */}
      {activeTab === 'overview' && (
        <div className="space-y-4">

          {/* AI Insights — auto-loaded */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="flex items-center justify-between mb-3">
              <div className="flex items-center gap-2">
                <Brain className="w-4 h-4 text-violet-400" />
                <span className="text-sm font-semibold text-white">AI Wealth Insights</span>
                {insights?.health_label && (
                  <span className={`text-[10px] px-2 py-0.5 rounded-full border ${
                    insights.health_label === 'Excellent' ? 'border-emerald-700 bg-emerald-950/40 text-emerald-300' :
                    insights.health_label === 'Good' ? 'border-blue-700 bg-blue-950/40 text-blue-300' :
                    'border-amber-700 bg-amber-950/40 text-amber-300'}`}>
                    {insights.health_label}
                    {insights.health_score != null && ` · ${insights.health_score}/100`}
                  </span>
                )}
              </div>
              <button onClick={loadInsights} disabled={insightsLoading}
                className="text-slate-500 hover:text-slate-300 disabled:opacity-40">
                <RefreshCw className={`w-3.5 h-3.5 ${insightsLoading ? 'animate-spin' : ''}`} />
              </button>
            </div>
            {insightsLoading && (
              <div className="flex items-center gap-2 text-xs text-slate-400 py-2">
                <Loader2 className="w-4 h-4 animate-spin text-violet-400" />
                Analysing your portfolio…
              </div>
            )}
            {!insightsLoading && insights?.insights && insights.insights.length > 0 && (
              <div className="space-y-2">
                {insights.insights.map((ins, i) => {
                  const Icon = INSIGHT_ICONS[ins.type] ?? Info;
                  return (
                    <div key={i} className={`flex items-start gap-2.5 rounded-xl border px-3 py-2.5 ${INSIGHT_COLORS[ins.priority] ?? INSIGHT_COLORS.low}`}>
                      <Icon className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
                      <div>
                        <div className="text-xs font-semibold">{ins.title}</div>
                        <div className="text-[11px] opacity-85 mt-0.5">{ins.message}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            {!insightsLoading && !insights && (
              <p className="text-xs text-slate-500">Could not load insights. Click refresh to retry.</p>
            )}
          </div>

          {/* This Month + SIP Summary */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
              <div className="flex items-center gap-2 mb-3">
                <Wallet className="w-4 h-4 text-emerald-400" />
                <span className="text-sm font-semibold text-white">This Month</span>
                <a href="/finance" className="ml-auto text-[10px] text-slate-500 hover:text-violet-400 flex items-center gap-0.5">
                  View all <ChevronRight className="w-3 h-3" />
                </a>
              </div>
              {financeSummary ? (
                <div className="grid grid-cols-3 gap-2">
                  {[
                    { label: 'Income', value: financeSummary.total_credit, color: 'text-emerald-400' },
                    { label: 'Spent', value: financeSummary.total_debit, color: 'text-red-400' },
                    { label: 'Net', value: financeSummary.net, color: gainColor(financeSummary.net) },
                  ].map(item => (
                    <div key={item.label} className="rounded-lg bg-slate-800/60 border border-slate-700 px-2 py-2 text-center">
                      <div className="text-[10px] text-slate-500 mb-0.5">{item.label}</div>
                      <div className={`text-xs font-bold ${item.color}`}>{val(item.value)}</div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-slate-500">No transactions this month</p>
              )}
            </div>

            {/* SIP Summary mini card */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
              <div className="flex items-center gap-2 mb-3">
                <CalendarDays className="w-4 h-4 text-violet-400" />
                <span className="text-sm font-semibold text-white">SIP Overview</span>
                <button onClick={() => setActiveTab('mf')}
                  className="ml-auto text-[10px] text-slate-500 hover:text-violet-400 flex items-center gap-0.5">
                  Details <ChevronRight className="w-3 h-3" />
                </button>
              </div>
              {sipData && sipData.schemes.length > 0 ? (
                <div className="space-y-1.5">
                  <div className="grid grid-cols-2 gap-2 mb-2">
                    <div className="rounded-lg bg-slate-800/60 border border-slate-700 px-2 py-2 text-center">
                      <div className="text-[10px] text-slate-500 mb-0.5">Monthly SIP</div>
                      <div className="text-xs font-bold text-violet-300">{val(sipData.total_monthly_sip)}</div>
                    </div>
                    <div className="rounded-lg bg-slate-800/60 border border-slate-700 px-2 py-2 text-center">
                      <div className="text-[10px] text-slate-500 mb-0.5">Total via SIP</div>
                      <div className="text-xs font-bold text-white">{val(sipData.total_sip_invested)}</div>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-500">{sipData.schemes.length} active SIP{sipData.schemes.length > 1 ? 's' : ''}</div>
                </div>
              ) : (
                <>
                  <p className="text-xs text-slate-500">No SIP data found. Upload your CAS PDF or add manually.</p>
                  <button onClick={() => setShowAddSIP(true)} className="mt-2 flex items-center gap-1 text-xs text-violet-400 hover:text-violet-300 border border-violet-700 rounded-lg px-2 py-1">
                    <Plus className="w-3 h-3" /> Add SIP Manually
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── Assets Tab ── */}
      {activeTab === 'assets' && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/80 overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
            <span className="text-sm font-semibold text-white">All Assets</span>
            <button onClick={() => setShowAddAsset(true)}
              className="flex items-center gap-1 text-xs text-violet-400 hover:text-violet-300">
              <Plus className="w-3.5 h-3.5" /> Add
            </button>
          </div>
          {assets.length === 0 ? (
            <div className="px-4 py-8 text-center text-sm text-slate-500">
              No assets yet. Click "Add Asset" to get started.
            </div>
          ) : (
            <div className="divide-y divide-slate-800">
              {assets.map(a => {
                const Icon = ASSET_ICONS[a.asset_type] ?? Wallet;
                const colorClass = ASSET_COLORS[a.asset_type] ?? ASSET_COLORS.OTHER;
                return (
                  <div key={a.id} className="flex items-center gap-3 px-4 py-3 hover:bg-slate-800/40 transition">
                    <div className={`w-8 h-8 rounded-xl border flex items-center justify-center flex-shrink-0 ${colorClass}`}>
                      <Icon className="w-4 h-4" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-sm font-medium text-white truncate">{a.name}</div>
                      <div className="text-[11px] text-slate-500">{a.institution || a.asset_type.replace('_', ' ')}</div>
                    </div>
                    <div className="text-right flex-shrink-0">
                      <div className="text-sm font-semibold text-white">{val(a.current_value)}</div>
                      <div className={`text-[11px] ${gainColor(a.gain)}`}>
                        {a.gain >= 0 ? '+' : ''}{val(a.gain)} ({pct(a.gain_pct)})
                      </div>
                    </div>
                    <button onClick={() => deleteAsset(a.id)} className="ml-2 text-slate-600 hover:text-red-400 transition flex-shrink-0">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* ── MF Tab ── */}
      {activeTab === 'mf' && (
        <div className="space-y-4">
          {/* Toolbar */}
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div>
              <span className="text-sm text-slate-400">
                {folios.length} folios · Total {val(folios.reduce((s, f) => s + f.current_value, 0))}
              </span>
              {casResult && <span className="ml-3 text-xs text-emerald-400">{casResult}</span>}
            </div>
            <div className="flex items-center gap-2">
              <input ref={casFileRef} type="file" accept=".pdf" className="hidden"
                onChange={e => {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  setCasPasswordModal({ file: f });
                  e.target.value = '';
                }}
              />
              <button onClick={() => casFileRef.current?.click()} disabled={casUploading}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-violet-700 bg-violet-950/40 text-xs text-violet-300 hover:bg-violet-900/40 disabled:opacity-40 transition">
                {casUploading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Upload className="w-3 h-3" />}
                {casUploading ? 'Parsing…' : 'Upload CAS PDF'}
              </button>
              <button onClick={() => api.post('/wealth/mf/refresh-nav').then(load)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-700 bg-slate-800 text-xs text-slate-300 hover:bg-slate-700 transition">
                <RefreshCw className="w-3 h-3" /> Refresh NAV
              </button>
            </div>
          </div>

          {/* SIP Tracker */}
          {sipData && sipData.schemes.length > 0 && (
            <div className="rounded-2xl border border-violet-900/50 bg-violet-950/20 overflow-hidden">
              <div className="flex items-center justify-between px-4 py-3 border-b border-violet-900/40">
                <div className="flex items-center gap-2">
                  <CalendarDays className="w-4 h-4 text-violet-400" />
                  <span className="text-sm font-semibold text-white">SIP Tracker</span>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-violet-900/60 border border-violet-700 text-violet-300">
                    {sipData.schemes.length} SIPs
                  </span>
                </div>
                <div className="flex items-center gap-4 text-right">
                  <div>
                    <div className="text-[10px] text-slate-500">Monthly</div>
                    <div className="text-sm font-bold text-violet-300">{val(sipData.total_monthly_sip)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-slate-500">Total Invested</div>
                    <div className="text-sm font-bold text-white">{val(sipData.total_sip_invested)}</div>
                  </div>
                </div>
              </div>
              <div className="divide-y divide-violet-900/30">
                {sipData.schemes.map((s, i) => (
                  <div key={i} className="flex items-center gap-3 px-4 py-3 hover:bg-violet-950/30 transition">
                    <div className="w-7 h-7 rounded-lg bg-violet-900/50 border border-violet-700 flex items-center justify-center flex-shrink-0">
                      <BarChart3 className="w-3.5 h-3.5 text-violet-400" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-xs font-medium text-white truncate">{s.scheme_name}</div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        {s.sip_count} installments
                        {s.first_sip_date && ` · since ${new Date(s.first_sip_date).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })}`}
                      </div>
                    </div>
                    <div className="text-right flex-shrink-0">
                      <div className="text-xs font-semibold text-white">{val(s.total_invested)}</div>
                      <div className="text-[11px] text-violet-400">~{val(s.monthly_amount)}/mo</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Folios list */}
          {folios.length === 0 ? (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/80 px-4 py-8 text-center">
              <BarChart3 className="w-8 h-8 text-slate-600 mx-auto mb-2" />
              <p className="text-sm text-slate-400 mb-1">No MF folios yet</p>
              <p className="text-xs text-slate-500">Upload your CAS PDF above to import all folios and SIP history automatically.</p>
            </div>
          ) : (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/80 overflow-hidden">
              <div className="px-4 py-2.5 border-b border-slate-800">
                <span className="text-xs font-semibold text-slate-400 uppercase tracking-wide">All Folios</span>
              </div>
              <div className="divide-y divide-slate-800">
                {folios.map(f => (
                  <div key={f.id} className="px-4 py-3 hover:bg-slate-800/40 transition">
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-medium text-white truncate">{f.scheme_name}</div>
                        <div className="text-[11px] text-slate-500 mt-0.5">
                          {f.amc} · {f.units?.toFixed(3)} units · NAV ₹{f.current_nav?.toFixed(2)}
                          {f.category && ` · ${f.category}`}
                        </div>
                      </div>
                      <div className="text-right flex-shrink-0">
                        <div className="text-sm font-semibold text-white">{val(f.current_value)}</div>
                        <div className={`text-[11px] ${gainColor(f.gain)}`}>
                          {f.gain >= 0 ? '+' : ''}{val(f.gain)} ({pct(f.gain_pct)})
                        </div>
                        {f.xirr != null && (
                          <div className="text-[10px] text-slate-500">XIRR {f.xirr.toFixed(1)}%</div>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── Goals Tab ── */}
      {activeTab === 'goals' && (
        <div className="space-y-3">
          {goals.length === 0 ? (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/80 px-4 py-8 text-center">
              <Target className="w-8 h-8 text-slate-600 mx-auto mb-2" />
              <p className="text-sm text-slate-400 mb-1">No goals yet</p>
              <p className="text-xs text-slate-500">Create goals in the Finance Tracker to track them here.</p>
              <a href="/finance" className="inline-block mt-3 text-xs text-violet-400 hover:text-violet-300">
                Go to Finance Tracker →
              </a>
            </div>
          ) : (
            goals.map(g => (
              <div key={g.id} className="rounded-xl border border-slate-800 bg-slate-900/80 px-4 py-4">
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-2">
                    <Target className="w-4 h-4 text-violet-400" />
                    <span className="text-sm font-semibold text-white">{g.name}</span>
                  </div>
                  <span className={`text-[10px] px-2 py-0.5 rounded-full border ${
                    g.priority === 'high' ? 'border-red-800 bg-red-950/40 text-red-300' :
                    g.priority === 'medium' ? 'border-amber-800 bg-amber-950/40 text-amber-300' :
                    'border-slate-700 bg-slate-800 text-slate-400'}`}>
                    {g.priority}
                  </span>
                </div>
                <div className="flex items-end justify-between mb-2">
                  <div>
                    <div className="text-xl font-bold text-white">{val(g.current_amount)}</div>
                    <div className="text-xs text-slate-500">of {val(g.target_amount)} target</div>
                  </div>
                  <div className="text-right">
                    <div className="text-sm font-semibold text-emerald-400">{g.progress_percent.toFixed(1)}%</div>
                    <div className="text-[11px] text-slate-500">{g.days_remaining} days left</div>
                  </div>
                </div>
                <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                  <div className="h-full rounded-full bg-gradient-to-r from-violet-500 to-emerald-400 transition-all"
                    style={{ width: `${Math.min(g.progress_percent, 100)}%` }} />
                </div>
                <div className="mt-2 text-[11px] text-slate-500">
                  Deadline: {new Date(g.deadline).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {showAddAsset && (
        <AddAssetModal onClose={() => setShowAddAsset(false)} onSaved={() => { load(); }} />
      )}

      {/* Manual SIP Modal */}
      {showAddSIP && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="w-full max-w-sm rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-bold text-white">Add SIP Manually</h3>
              <button onClick={() => setShowAddSIP(false)} className="text-slate-400 hover:text-white"><X className="w-4 h-4" /></button>
            </div>
            <div className="space-y-3">
              {[
                { key: 'scheme_name', label: 'Scheme Name', placeholder: 'e.g. Parag Parikh Flexi Cap Fund' },
                { key: 'amount', label: 'SIP Amount (Rs)', placeholder: '5000', type: 'number' },
                { key: 'txn_date', label: 'Date', placeholder: '', type: 'date' },
                { key: 'notes', label: 'Notes (optional)', placeholder: 'Instalment No. 1' },
              ].map(f => (
                <div key={f.key}>
                  <label className="text-[11px] text-slate-400 uppercase tracking-wide">{f.label}</label>
                  <input type={f.type || 'text'} placeholder={f.placeholder}
                    value={(sipForm as any)[f.key]}
                    onChange={e => setSipForm(p => ({ ...p, [f.key]: e.target.value }))}
                    className="w-full mt-1 bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-violet-500"
                  />
                </div>
              ))}
            </div>
            <div className="flex gap-2 mt-4">
              <button
                disabled={sipSaving || !sipForm.scheme_name || !sipForm.amount}
                onClick={async () => {
                  setSipSaving(true);
                  try {
                    await api.post('/wealth/sip/manual', {
                      asset_type: 'MF',
                      asset_name: sipForm.scheme_name,
                      txn_date: sipForm.txn_date,
                      txn_type: 'SIP',
                      amount: parseFloat(sipForm.amount),
                      notes: sipForm.notes || undefined,
                    });
                    setShowAddSIP(false);
                    setSipForm({ scheme_name: '', amount: '', txn_date: new Date().toISOString().slice(0,10), notes: '' });
                    load();
                  } catch { /* silent */ } finally { setSipSaving(false); }
                }}
                className="flex-1 py-2 bg-violet-600 hover:bg-violet-500 disabled:opacity-40 rounded-xl text-sm font-semibold text-white transition">
                {sipSaving ? 'Saving...' : 'Add SIP'}
              </button>
              <button onClick={() => setShowAddSIP(false)} className="px-4 py-2 bg-slate-800 border border-slate-700 rounded-xl text-sm text-slate-300 hover:bg-slate-700">Cancel</button>
            </div>
          </div>
        </div>
      )}
      {/* CAS Password Modal */}
      {casPasswordModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="w-full max-w-sm rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-sm font-bold text-white">CAS PDF Password</h3>
              <button onClick={() => { setCasPasswordModal(null); setCasPassword(''); }}
                className="text-slate-400 hover:text-white"><X className="w-4 h-4" /></button>
            </div>
            <p className="text-xs text-slate-400 mb-3">
              CAS PDFs are encrypted with your <span className="text-white font-semibold">PAN number</span> as the password (e.g. <span className="font-mono text-violet-300">ABCDE1234F</span>). Leave blank if unprotected.
            </p>
            <input
              type="password"
              placeholder="Enter PAN or password"
              value={casPassword}
              onChange={e => setCasPassword(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && uploadCAS(casPasswordModal.file, casPassword)}
              autoFocus
              className="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-violet-500 mb-3 font-mono tracking-widest"
            />
            <div className="flex gap-2">
              <button
                onClick={() => uploadCAS(casPasswordModal.file, casPassword)}
                disabled={casUploading}
                className="flex-1 py-2 bg-violet-600 hover:bg-violet-500 disabled:opacity-40 rounded-xl text-sm font-semibold text-white transition flex items-center justify-center gap-2">
                {casUploading ? <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Parsing&hellip;</> : 'Upload & Parse'}
              </button>
              <button onClick={() => { setCasPasswordModal(null); setCasPassword(''); }}
                className="px-4 py-2 bg-slate-800 border border-slate-700 rounded-xl text-sm text-slate-300 hover:bg-slate-700">Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
