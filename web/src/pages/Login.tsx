import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { authAPI, authTokenStore } from '../lib/api';
import {
  ExternalLink,
  CheckCircle,
  AlertTriangle,
  ArrowRight,
  Key,
  SkipForward,
  Bot,
  Globe2,
  ShieldCheck,
  Target,
  TrendingUp,
} from 'lucide-react';

type Step = 'login' | 'broker';

interface BrokerStatus {
  has_token: boolean;       // true only if token exists AND liveness ping passed
  token_found: boolean;     // token string exists in DB/env
  token_valid: boolean;     // liveness ping passed
  broker: string;
  login_url: string | null;
  error: string | null;
}

const BROKER_META: Record<string, { label: string; color: string; tokenHint: string; docsUrl: string }> = {
  ZERODHA: {
    label: 'Zerodha (Kite)',
    color: 'text-blue-400',
    tokenHint:
      'After logging in, Zerodha redirects to your callback URL. Copy the access_token from the URL or your Kite developer console.',
    docsUrl: 'https://kite.trade/docs/connect/v3/user/#login-flow',
  },
  INDMONEY: {
    label: 'INDMoney / INDstocks',
    color: 'text-emerald-400',
    tokenHint:
      'Get your access token from the INDstocks developer portal or your broker dashboard and paste it below.',
    docsUrl: 'https://api-docs.indstocks.com/',
  },
};

function Login() {
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>('login');

  // Login step
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loginLoading, setLoginLoading] = useState(false);

  // Broker step
  const [brokerStatus, setBrokerStatus] = useState<BrokerStatus | null>(null);
  const [accessToken, setAccessToken] = useState('');
  const [tokenError, setTokenError] = useState('');
  const [tokenLoading, setTokenLoading] = useState(false);
  const [tokenSaved, setTokenSaved] = useState(false);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError('');
    setLoginLoading(true);
    try {
      const response = await authAPI.login(username, password);
      const { access_token } = response.data;
      authTokenStore.set(access_token);

      try {
        const _base = (import.meta as any).env?.VITE_API_BASE || '';
        const r = await fetch(`${_base}/broker/token-status`, {
          headers: { Authorization: `Bearer ${access_token}` },
        });
        if (r.ok) {
          const status: BrokerStatus = await r.json();
          // Always show broker step — tokens expire daily, user should confirm each session
          setBrokerStatus(status);
          setStep('broker');
          return;
        }
      } catch {
        // token-status failure must not block login
      }

      navigate('/');
    } catch (err: any) {
      if (err.response?.status === 401) {
        setLoginError('Invalid username or password');
      } else {
        setLoginError(err.response?.data?.detail || 'Login failed. Please try again.');
      }
    } finally {
      setLoginLoading(false);
    }
  };

  const handleSaveToken = async () => {
    if (!accessToken.trim()) {
      setTokenError('Please paste your access token');
      return;
    }
    setTokenError('');
    setTokenLoading(true);
    try {
      const token = authTokenStore.get();
      const _base = (import.meta as any).env?.VITE_API_BASE || '';
      const r = await fetch(`${_base}/broker/set-token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ access_token: accessToken.trim() }),
      });
      if (!r.ok) {
        const d = await r.json();
        setTokenError(d.detail || 'Failed to save token');
        return;
      }
      setTokenSaved(true);
      setTimeout(() => navigate('/'), 1200);
    } catch {
      setTokenError('Network error. Please try again.');
    } finally {
      setTokenLoading(false);
    }
  };

  // ── Step 1: Login ──────────────────────────────────────────────────────
  if (step === 'login') {
    return (
      <div className="min-h-screen flex items-center justify-center terminal-shell p-4">
        <div className="w-full max-w-5xl grid gap-5 lg:grid-cols-[1.05fr_0.95fr]">
          <div className="relative overflow-hidden rounded-2xl border border-blue-500/20 bg-gradient-to-br from-slate-950 via-blue-950/80 to-slate-950 p-8 text-white shadow-2xl">
            <div className="absolute -right-20 -top-20 h-64 w-64 rounded-full bg-blue-500/10 blur-3xl" />
            <div className="relative">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-400 to-blue-500 shadow-lg">
                  <TrendingUp size={22} />
                </div>
                <div>
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-blue-300">FastTrade</p>
                  <h2 className="text-2xl font-bold">AI Trading Platform</h2>
                </div>
              </div>
              <p className="mt-5 max-w-xl text-sm leading-6 text-slate-300">
                One platform for Indian and US market analysis, option strategies, AI agents, broker execution, risk control, and post-trade learning.
              </p>
              <div className="mt-7 grid gap-3 sm:grid-cols-2">
                <div className="rounded-xl border border-white/10 bg-white/5 p-4">
                  <Bot size={18} className="text-blue-300" />
                  <p className="mt-2 text-sm font-semibold">AI Agents & ML</p>
                  <p className="mt-1 text-xs leading-5 text-slate-400">Technical, sentiment, news, fundamentals, bull/bear analysis and ML signals.</p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-4">
                  <Target size={18} className="text-violet-300" />
                  <p className="mt-2 text-sm font-semibold">Options & Auto-Trader</p>
                  <p className="mt-1 text-xs leading-5 text-slate-400">Spreads, strikes, Greeks, risk gates, scheduled entries and exits.</p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-4">
                  <Globe2 size={18} className="text-emerald-300" />
                  <p className="mt-2 text-sm font-semibold">Indian & US Markets</p>
                  <p className="mt-1 text-xs leading-5 text-slate-400">NSE/BSE/FO workflows plus live US stocks and ETFs through INDmoney.</p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-4">
                  <ShieldCheck size={18} className="text-amber-300" />
                  <p className="mt-2 text-sm font-semibold">Risk & Execution</p>
                  <p className="mt-1 text-xs leading-5 text-slate-400">Paper/live modes, broker confirmation, P&L, positions and reconciliation.</p>
                </div>
              </div>
              <div className="mt-7 flex flex-wrap gap-2 text-[11px] text-slate-300">
                <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1">Zerodha</span>
                <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1">INDMoney</span>
                <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1">Options</span>
                <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1">US Stocks</span>
                <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1">AI Agents</span>
              </div>
            </div>
          </div>

          <div className="card-glass p-8">
            <div className="text-center mb-8">
              <h1 className="text-3xl font-bold text-primary mb-2">FastTrade Terminal</h1>
              <p className="text-muted-foreground">Sign in to access AI analysis, options, auto-trading, US stocks, risk and portfolio intelligence.</p>
            </div>

            {loginError && (
              <div className="mb-6 p-4 rounded-lg bg-destructive/10 border border-destructive/50">
                <p className="text-destructive text-sm">{loginError}</p>
              </div>
            )}

            <form onSubmit={handleLogin} className="space-y-6">
              <div>
                <label htmlFor="username" className="block text-sm font-medium text-foreground mb-2">
                  Username
                </label>
                <input
                  id="username"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                  autoFocus
                  className="w-full px-4 py-2 bg-background border border-border rounded-lg
                             text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2
                             focus:ring-ring focus:border-transparent"
                  placeholder="Enter username"
                  disabled={loginLoading}
                />
              </div>

              <div>
                <label htmlFor="password" className="block text-sm font-medium text-foreground mb-2">
                  Password
                </label>
                <input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  className="w-full px-4 py-2 bg-background border border-border rounded-lg
                             text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2
                             focus:ring-ring focus:border-transparent"
                  placeholder="Enter password"
                  disabled={loginLoading}
                />
              </div>

              <button
                type="submit"
                disabled={loginLoading}
                className="w-full py-3 px-4 bg-primary hover:opacity-90 text-primary-foreground
                           font-semibold rounded-lg transition-colors disabled:opacity-50
                           disabled:cursor-not-allowed"
              >
                {loginLoading ? 'Signing in...' : 'Sign In'}
              </button>
            </form>

            <div className="mt-8 text-center text-sm text-muted-foreground">
              <p>Secured by FastTradeApp Authentication · Paper/live execution modes supported</p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ── Step 2: Broker Token Setup ─────────────────────────────────────────
  const broker = brokerStatus?.broker ?? 'ZERODHA';
  const meta = BROKER_META[broker] ?? BROKER_META['ZERODHA'];

  return (
    <div className="min-h-screen flex items-center justify-center terminal-shell p-4">
      <div className="w-full max-w-lg">
        <div className="card-glass p-8">

          {/* Header */}
          <div className="flex items-center gap-3 mb-2">
            <div className="w-8 h-8 rounded-full bg-emerald-500/20 border border-emerald-500/40 flex items-center justify-center">
              <span className="text-emerald-400 text-sm font-bold">2</span>
            </div>
            <div>
              <h2 className="text-xl font-bold text-foreground">Connect Your Broker</h2>
              <p className="text-xs text-muted-foreground">
                Step 2 of 2 — Active broker:{' '}
                <span className={`font-semibold ${meta.color}`}>{meta.label}</span>
              </p>
            </div>
          </div>

          {/* Warning / Status */}
          <div className={`mt-4 mb-6 p-3 rounded-lg flex items-start gap-2 ${
            brokerStatus?.token_valid
              ? 'bg-emerald-500/10 border border-emerald-500/30'
              : 'bg-amber-500/10 border border-amber-500/30'
          }`}>
            {brokerStatus?.token_valid
              ? <CheckCircle size={16} className="text-emerald-400 mt-0.5 flex-shrink-0" />
              : <AlertTriangle size={16} className="text-amber-400 mt-0.5 flex-shrink-0" />}
            <p className={`text-xs ${brokerStatus?.token_valid ? 'text-emerald-600 dark:text-emerald-300' : 'text-amber-600 dark:text-amber-300'}`}>
              {brokerStatus?.token_valid
                ? <>Active <span className="font-semibold">{meta.label}</span> token found. You can continue or paste a fresh token to replace it.</>
                : brokerStatus?.token_found
                  ? <>Existing <span className="font-semibold">{meta.label}</span> token is <span className="font-semibold text-destructive">expired or invalid</span>. Please provide a fresh token.</>
                  : <>No active <span className="font-semibold">{meta.label}</span> token found. Without it, schedulers, live quotes, and candle backfill will not work.</>
              }
            </p>
          </div>

          {tokenSaved ? (
            <div className="flex flex-col items-center gap-3 py-6">
              <CheckCircle size={40} className="text-emerald-400" />
              <p className="text-emerald-500 font-semibold">Broker token activated!</p>
              <p className="text-xs text-muted-foreground">Redirecting to dashboard…</p>
            </div>
          ) : (
            <>
              {/* Zerodha: show OAuth login button */}
              {broker === 'ZERODHA' && (
                <div className="mb-5">
                  <p className="text-sm font-medium text-foreground mb-2">
                    Step A — Log in to Zerodha and copy your access token
                  </p>
                  {brokerStatus?.login_url ? (
                    <a
                      href={brokerStatus.login_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg
                                 bg-blue-500/20 border border-blue-500/40 text-blue-500
                                 hover:bg-blue-500/30 transition text-sm font-medium"
                    >
                      <ExternalLink size={14} />
                      Open Zerodha Login
                    </a>
                  ) : (
                    <p className="text-xs text-muted-foreground italic">
                      ZERODHA_API_KEY not set in .env — configure it and restart the backend.
                    </p>
                  )}
                  <p className="text-xs text-muted-foreground mt-2">{meta.tokenHint}</p>
                </div>
              )}

              {/* INDMoney: no OAuth redirect, just paste */}
              {broker === 'INDMONEY' && (
                <div className="mb-5">
                  <p className="text-sm font-medium text-foreground mb-1">
                    Get your INDstocks access token
                  </p>
                  <p className="text-xs text-muted-foreground mb-2">{meta.tokenHint}</p>
                  <a
                    href={meta.docsUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 text-xs text-emerald-500 hover:text-emerald-400 transition"
                  >
                    <ExternalLink size={12} />
                    INDstocks API docs
                  </a>
                </div>
              )}

              {/* Paste token — same for both brokers */}
              <div className="mb-5">
                <label className="block text-sm font-medium text-foreground mb-2">
                  {broker === 'ZERODHA' ? 'Step B — ' : ''}Paste access token
                </label>
                <div className="flex gap-2">
                  <div className="relative flex-1">
                    <Key size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
                    <input
                      type="text"
                      value={accessToken}
                      onChange={(e) => setAccessToken(e.target.value)}
                      placeholder={`Paste ${meta.label} access token…`}
                      className="w-full pl-9 pr-4 py-2.5 bg-background border border-border rounded-lg
                                 text-foreground placeholder:text-muted-foreground text-sm focus:outline-none focus:ring-2
                                 focus:ring-ring focus:border-transparent font-mono"
                    />
                  </div>
                  <button
                    onClick={handleSaveToken}
                    disabled={tokenLoading || !accessToken.trim()}
                    className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-primary
                               hover:opacity-90 text-primary-foreground font-semibold text-sm transition
                               disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <ArrowRight size={14} />
                    {tokenLoading ? 'Saving…' : 'Activate'}
                  </button>
                </div>
                {tokenError && <p className="text-destructive text-xs mt-2">{tokenError}</p>}
              </div>

              {/* Divider */}
              <div className="flex items-center gap-3 my-4">
                <div className="flex-1 h-px bg-border" />
                <span className="text-xs text-muted-foreground">or</span>
                <div className="flex-1 h-px bg-border" />
              </div>

              {/* Skip / Continue */}
              <button
                onClick={() => navigate('/')}
                className="w-full flex items-center justify-center gap-2 py-2.5 px-4 rounded-lg
                           border border-border text-muted-foreground hover:text-foreground
                           hover:border-border/80 transition text-sm"
              >
                <SkipForward size={14} />
                {brokerStatus?.token_valid ? 'Continue with existing token' : 'Skip for now — I\'ll set it up in Settings'}
              </button>
              <p className="text-[11px] text-muted-foreground/60 text-center mt-2">
                {brokerStatus?.token_valid
                  ? 'Your existing token is active and schedulers are running.'
                  : 'Schedulers and live data will be unavailable until a token is set.'}
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default Login;
