import { useEffect, useRef, useState } from 'react';
import { Bot, ChevronDown, Loader2, Send, Settings2, Trash2, User, Zap } from 'lucide-react';
import api from '../lib/api';

interface ModelOption {
  id: string;
  provider: string;
  model: string;
}

interface Message {
  role: 'user' | 'assistant';
  content: string;
  model?: string;
  provider?: string;
  error?: boolean;
}

const DEFAULT_SYSTEM = `You are an expert AI assistant for Indian financial markets (NSE/BSE). Answer clearly and concisely. Use ₹ for Indian rupees. Never invent prices or market data.`;

const PROVIDER_COLORS: Record<string, string> = {
  'Primary (NVIDIA/Custom)': 'text-green-400 bg-green-950 border-green-800',
  OpenRouter: 'text-purple-400 bg-purple-950 border-purple-800',
  Gemini: 'text-blue-400 bg-blue-950 border-blue-800',
  Groq: 'text-orange-400 bg-orange-950 border-orange-800',
};

const PROVIDER_DOT: Record<string, string> = {
  'Primary (NVIDIA/Custom)': 'bg-green-400',
  OpenRouter: 'bg-purple-400',
  Gemini: 'bg-blue-400',
  Groq: 'bg-orange-400',
};

const QUICK_PROMPTS = [
  'Explain Nifty 50 options chain in simple terms',
  'What is IV crush and when does it happen?',
  'Write a Python script to fetch NSE stock data',
  'Compare Bull Call Spread vs Bull Put Spread',
  'What are the key risk metrics for an options portfolio?',
];

export default function ModelPlayground() {
  const [models, setModels] = useState<ModelOption[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [systemPrompt, setSystemPrompt] = useState(DEFAULT_SYSTEM);
  const [showSettings, setShowSettings] = useState(false);
  const [temperature, setTemperature] = useState(0.3);
  const [maxTokens, setMaxTokens] = useState(1500);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadingModels, setLoadingModels] = useState(true);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.get('/simple-ai/models')
      .then(r => {
        const list: ModelOption[] = r.data.models || [];
        setModels(list);
        if (list.length) setSelectedId(list[0].id);
      })
      .catch(() => {})
      .finally(() => setLoadingModels(false));
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  const selectedModel = models.find(m => m.id === selectedId);

  const groupedModels = models.reduce<Record<string, ModelOption[]>>((acc, m) => {
    (acc[m.provider] ??= []).push(m);
    return acc;
  }, {});

  const send = async (text: string) => {
    if (!text.trim() || loading || !selectedId) return;
    const userMsg: Message = { role: 'user', content: text.trim() };
    const history = messages.map(m => ({ role: m.role, content: m.content }));
    setMessages(prev => [...prev, userMsg]);
    setInput('');
    setLoading(true);
    try {
      const { data } = await api.post('/simple-ai/chat', {
        message: text.trim(),
        history,
        system_prompt: systemPrompt,
        temperature,
        max_tokens: maxTokens,
        model_id: selectedId,
      });
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: data.answer,
        model: data.model,
        provider: data.provider,
      }]);
    } catch (err: any) {
      const detail = err?.response?.data?.detail || 'Request failed';
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `⚠️ Error: ${detail}`,
        error: true,
      }]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex flex-col h-full gap-3 overflow-hidden">

      {/* ── Header ── */}
      <div className="flex-none flex items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/90 px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-violet-600 to-blue-600 flex items-center justify-center">
            <Zap className="w-4 h-4 text-white" />
          </div>
          <div>
            <h1 className="text-sm font-bold text-white">Model Playground</h1>
            <p className="text-[11px] text-slate-500">Test any configured LLM provider directly</p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {/* Model selector */}
          <div className="relative">
            <button
              onClick={() => setDropdownOpen(v => !v)}
              disabled={loadingModels}
              className="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-700 bg-slate-800 hover:bg-slate-700 text-sm text-white transition min-w-[220px] disabled:opacity-50"
            >
              {loadingModels ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-slate-400" />
              ) : selectedModel ? (
                <>
                  <span className={`w-2 h-2 rounded-full flex-shrink-0 ${PROVIDER_DOT[selectedModel.provider] ?? 'bg-slate-400'}`} />
                  <span className="flex-1 text-left truncate text-xs">{selectedModel.model}</span>
                  <span className={`text-[10px] px-1.5 py-0.5 rounded-full border flex-shrink-0 ${PROVIDER_COLORS[selectedModel.provider] ?? 'text-slate-400 bg-slate-800 border-slate-700'}`}>
                    {selectedModel.provider.split(' ')[0]}
                  </span>
                </>
              ) : (
                <span className="text-slate-400 text-xs">No models configured</span>
              )}
              <ChevronDown className="w-3.5 h-3.5 text-slate-400 flex-shrink-0" />
            </button>

            {dropdownOpen && (
              <div className="absolute top-full mt-1 right-0 z-50 w-80 rounded-xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
                <div className="max-h-72 overflow-y-auto">
                  {Object.entries(groupedModels).map(([provider, items]) => (
                    <div key={provider}>
                      <div className={`px-3 py-1.5 text-[10px] font-bold uppercase tracking-widest border-b border-slate-800 ${PROVIDER_COLORS[provider] ?? 'text-slate-400'}`}>
                        {provider}
                      </div>
                      {items.map(m => (
                        <button
                          key={m.id}
                          onClick={() => { setSelectedId(m.id); setDropdownOpen(false); }}
                          className={`w-full text-left px-3 py-2 text-xs hover:bg-slate-800 transition flex items-center gap-2 ${m.id === selectedId ? 'bg-slate-800 text-white' : 'text-slate-300'}`}
                        >
                          <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${PROVIDER_DOT[provider] ?? 'bg-slate-400'}`} />
                          <span className="truncate">{m.model}</span>
                        </button>
                      ))}
                    </div>
                  ))}
                  {models.length === 0 && (
                    <div className="px-3 py-4 text-xs text-slate-500 text-center">
                      No providers configured. Add API keys to .env
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          <button
            onClick={() => setShowSettings(v => !v)}
            className={`p-2 rounded-xl border transition ${showSettings ? 'border-violet-600 bg-violet-950/40 text-violet-300' : 'border-slate-700 bg-slate-800 text-slate-400 hover:text-slate-200'}`}
            title="Settings"
          >
            <Settings2 className="w-4 h-4" />
          </button>

          <button
            onClick={() => setMessages([])}
            className="p-2 rounded-xl border border-slate-700 bg-slate-800 text-slate-400 hover:text-red-400 hover:border-red-800 transition"
            title="Clear chat"
          >
            <Trash2 className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* ── Settings panel ── */}
      {showSettings && (
        <div className="flex-none rounded-2xl border border-slate-800 bg-slate-900/90 px-4 py-3 space-y-3">
          <div>
            <label className="text-[11px] uppercase tracking-widest text-slate-500 mb-1 block">System Prompt</label>
            <textarea
              value={systemPrompt}
              onChange={e => setSystemPrompt(e.target.value)}
              rows={3}
              className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-violet-500 resize-none"
            />
          </div>
          <div className="flex gap-6">
            <div className="flex-1">
              <label className="text-[11px] uppercase tracking-widest text-slate-500 mb-1 block">
                Temperature: <span className="text-white">{temperature}</span>
              </label>
              <input
                type="range" min={0} max={1.5} step={0.05}
                value={temperature}
                onChange={e => setTemperature(Number(e.target.value))}
                className="w-full accent-violet-500"
              />
            </div>
            <div className="flex-1">
              <label className="text-[11px] uppercase tracking-widest text-slate-500 mb-1 block">
                Max Tokens: <span className="text-white">{maxTokens}</span>
              </label>
              <input
                type="range" min={100} max={8000} step={100}
                value={maxTokens}
                onChange={e => setMaxTokens(Number(e.target.value))}
                className="w-full accent-violet-500"
              />
            </div>
          </div>
        </div>
      )}

      {/* ── Chat area ── */}
      <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-1">

        {/* Empty state */}
        {messages.length === 0 && !loading && (
          <div className="flex flex-col items-center justify-center h-full gap-6 py-12">
            <div className="w-16 h-16 rounded-2xl bg-gradient-to-br from-violet-600/30 to-blue-600/20 border border-violet-700/40 flex items-center justify-center">
              <Bot className="w-8 h-8 text-violet-300" />
            </div>
            <div className="text-center">
              <p className="text-slate-300 font-medium mb-1">
                {selectedModel ? `${selectedModel.model}` : 'Select a model to start'}
              </p>
              <p className="text-slate-500 text-sm">Ask anything or pick a quick prompt below</p>
            </div>
            <div className="flex flex-wrap gap-2 justify-center max-w-2xl">
              {QUICK_PROMPTS.map(p => (
                <button
                  key={p}
                  onClick={() => send(p)}
                  disabled={!selectedId}
                  className="text-xs px-3 py-1.5 rounded-full border border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700 hover:text-white transition disabled:opacity-40"
                >
                  {p}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Messages */}
        {messages.map((m, i) => (
          <div key={i} className={`flex gap-3 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            {m.role === 'assistant' && (
              <div className="w-8 h-8 rounded-full bg-gradient-to-br from-violet-600 to-blue-600 flex items-center justify-center flex-shrink-0 mt-0.5">
                <Bot className="w-4 h-4 text-white" />
              </div>
            )}
            <div className="max-w-2xl space-y-1">
              {m.role === 'assistant' && (m.model || m.provider) && (
                <div className="flex items-center gap-1.5">
                  {m.provider && (
                    <span className={`text-[10px] px-1.5 py-0.5 rounded-full border ${PROVIDER_COLORS[m.provider] ?? 'text-slate-400 bg-slate-800 border-slate-700'}`}>
                      {m.provider.split(' ')[0]}
                    </span>
                  )}
                  {m.model && <span className="text-[10px] text-slate-500">{m.model}</span>}
                </div>
              )}
              <div className={`rounded-xl px-4 py-3 text-sm border whitespace-pre-wrap ${
                m.role === 'user'
                  ? 'bg-blue-600 text-white border-blue-500/60'
                  : m.error
                    ? 'bg-red-950 text-red-300 border-red-800'
                    : 'bg-slate-800 text-slate-100 border-slate-700'
              }`}>
                {m.content}
              </div>
            </div>
            {m.role === 'user' && (
              <div className="w-8 h-8 rounded-full bg-slate-600 flex items-center justify-center flex-shrink-0 mt-0.5">
                <User className="w-4 h-4 text-white" />
              </div>
            )}
          </div>
        ))}

        {/* Thinking */}
        {loading && (
          <div className="flex gap-3">
            <div className="w-8 h-8 rounded-full bg-gradient-to-br from-violet-600 to-blue-600 flex items-center justify-center flex-shrink-0">
              <Bot className="w-4 h-4 text-white" />
            </div>
            <div className="rounded-xl px-4 py-3 border border-slate-700 bg-slate-800 flex items-center gap-2">
              <Loader2 className="w-4 h-4 animate-spin text-violet-400" />
              <span className="text-sm text-slate-400">
                {selectedModel ? `${selectedModel.model} is thinking…` : 'Thinking…'}
              </span>
            </div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* ── Input bar ── */}
      <div className="flex-none">
        <div className="flex gap-2">
          <input
            className="flex-1 bg-slate-800 border border-slate-700 rounded-xl px-4 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-violet-500"
            placeholder={selectedModel ? `Message ${selectedModel.model}…` : 'Select a model first…'}
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && !e.shiftKey && (e.preventDefault(), send(input))}
            disabled={loading || !selectedId}
          />
          <button
            onClick={() => send(input)}
            disabled={loading || !input.trim() || !selectedId}
            className="px-3 py-2.5 bg-violet-600 hover:bg-violet-500 disabled:opacity-40 rounded-xl transition"
          >
            <Send className="w-4 h-4 text-white" />
          </button>
        </div>
        {selectedModel && (
          <p className="text-[10px] text-slate-600 mt-1 px-1">
            {selectedModel.provider} · {selectedModel.model} · temp {temperature} · {maxTokens} tokens
          </p>
        )}
      </div>

      {/* Close dropdown on outside click */}
      {dropdownOpen && (
        <div className="fixed inset-0 z-40" onClick={() => setDropdownOpen(false)} />
      )}
    </div>
  );
}
