import React, { useState, useEffect, useCallback } from 'react';
import { Target, Plus, Trash2, CheckCircle, TrendingUp, Pencil } from 'lucide-react';
import { financeAPI, wealthAPI } from '../lib/api';

interface SavingsGoal {
  id: number;
  name: string;
  target_amount: number;
  current_amount: number;
  deadline: string;
  priority: string;
  progress_percent: number;
  days_remaining: number;
}

const fmt = (v: number) => `₹${v.toLocaleString('en-IN')}`;

export default function SavingsGoalsWidget() {
  const [goals, setGoals] = useState<SavingsGoal[]>([]);
  const [totalInvestment, setTotalInvestment] = useState<number | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editAmount, setEditAmount] = useState('');
  const [formData, setFormData] = useState({
    name: '',
    target_amount: 0,
    deadline: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString().split('T')[0],
    priority: 'medium',
  });

  const loadGoals = useCallback(async () => {
    try {
      const res = await financeAPI.getSavingsGoals();
      setGoals(res.data);
    } catch (e) {
      console.error('Failed to load savings goals:', e);
    }
  }, []);

  const loadInvestment = useCallback(async () => {
    try {
      const res = await wealthAPI.getSummary();
      setTotalInvestment(res.data.total_current_value ?? null);
    } catch {
      // wealth summary unavailable — silently skip
    }
  }, []);

  useEffect(() => {
    loadGoals();
    loadInvestment();
    // Refresh investment value every 60s
    const interval = setInterval(loadInvestment, 60_000);
    return () => clearInterval(interval);
  }, [loadGoals, loadInvestment]);

  const handleAddGoal = async () => {
    if (!formData.name || formData.target_amount <= 0) return;
    try {
      await financeAPI.createSavingsGoal(formData);
      setFormData({
        name: '',
        target_amount: 0,
        deadline: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString().split('T')[0],
        priority: 'medium',
      });
      setShowForm(false);
      await loadGoals();
    } catch (e) {
      console.error('Failed to add savings goal:', e);
    }
  };

  const handleUpdateAmount = async (id: number) => {
    const amount = parseFloat(editAmount);
    if (isNaN(amount) || amount < 0) return;
    try {
      await financeAPI.updateSavingsGoalAmount(id, amount);
      setEditingId(null);
      setEditAmount('');
      await loadGoals();
    } catch (e) {
      console.error('Failed to update savings goal:', e);
    }
  };

  const handleUseInvestment = async (id: number) => {
    if (totalInvestment === null) return;
    try {
      await financeAPI.updateSavingsGoalAmount(id, totalInvestment);
      await loadGoals();
    } catch (e) {
      console.error('Failed to sync investment value:', e);
    }
  };

  const handleDeleteGoal = async (id: number) => {
    try {
      await financeAPI.deleteSavingsGoal(id);
      await loadGoals();
    } catch (e) {
      console.error('Failed to delete savings goal:', e);
    }
  };

  const getPriorityColor = (p: string) =>
    ({ high: 'text-red-400', medium: 'text-yellow-400', low: 'text-green-400' }[p] ?? 'text-slate-400');

  const getProgressColor = (pct: number) => {
    if (pct >= 100) return 'bg-green-500';
    if (pct >= 75)  return 'bg-blue-500';
    if (pct >= 50)  return 'bg-purple-500';
    if (pct >= 25)  return 'bg-orange-500';
    return 'bg-red-500';
  };

  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-xl p-4">
      {/* Header */}
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-lg font-semibold flex items-center gap-2 text-white">
          <Target size={20} /> Savings Goals
        </h3>
        <button
          onClick={() => setShowForm(!showForm)}
          className="px-3 py-1 bg-blue-600 hover:bg-blue-700 rounded text-sm text-white flex items-center gap-1"
        >
          <Plus size={16} /> Add
        </button>
      </div>

      {/* Total Investment Banner */}
      {totalInvestment !== null && (
        <div className="flex items-center gap-2 bg-emerald-900/30 border border-emerald-700/40 rounded-lg px-3 py-2 mb-3">
          <TrendingUp size={15} className="text-emerald-400 shrink-0" />
          <span className="text-xs text-slate-300">Total Portfolio Value:</span>
          <span className="text-sm font-bold text-emerald-400">{fmt(totalInvestment)}</span>
          <span className="text-xs text-slate-500 ml-auto">live · updates every 60s</span>
        </div>
      )}

      {/* Add Form */}
      {showForm && (
        <div className="bg-slate-700/50 rounded-lg p-4 mb-4 space-y-3">
          <input
            type="text"
            placeholder="Goal Name (e.g., Finance Freedom)"
            value={formData.name}
            onChange={(e) => setFormData({ ...formData, name: e.target.value })}
            className="w-full bg-slate-600 text-white px-3 py-2 rounded text-sm"
          />
          <div className="grid grid-cols-2 gap-3">
            <input
              type="number"
              placeholder="Target Amount (₹)"
              value={formData.target_amount || ''}
              onChange={(e) => setFormData({ ...formData, target_amount: parseFloat(e.target.value) })}
              className="bg-slate-600 text-white px-3 py-2 rounded text-sm"
            />
            <input
              type="date"
              value={formData.deadline}
              onChange={(e) => setFormData({ ...formData, deadline: e.target.value })}
              className="bg-slate-600 text-white px-3 py-2 rounded text-sm"
            />
          </div>
          <select
            value={formData.priority}
            onChange={(e) => setFormData({ ...formData, priority: e.target.value })}
            className="w-full bg-slate-600 text-white px-3 py-2 rounded text-sm"
          >
            <option value="high">🔴 High Priority</option>
            <option value="medium">🟡 Medium Priority</option>
            <option value="low">🟢 Low Priority</option>
          </select>
          <div className="flex gap-2">
            <button onClick={handleAddGoal} className="flex-1 bg-green-600 hover:bg-green-700 text-white py-2 rounded text-sm">
              Save
            </button>
            <button onClick={() => setShowForm(false)} className="flex-1 bg-slate-600 hover:bg-slate-700 text-white py-2 rounded text-sm">
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Goals List */}
      <div className="space-y-3 max-h-96 overflow-y-auto">
        {goals.length === 0 ? (
          <p className="text-slate-400 text-sm text-center py-4">No savings goals</p>
        ) : (
          goals.map((goal) => (
            <div key={goal.id} className="bg-slate-700/30 p-3 rounded">
              {/* Title row */}
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-2">
                  {goal.progress_percent >= 100 && <CheckCircle size={16} className="text-green-400" />}
                  <span className="text-white font-medium text-sm">{goal.name}</span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => { setEditingId(goal.id); setEditAmount(String(goal.current_amount)); }}
                    className="text-slate-400 hover:text-blue-400"
                    title="Update saved amount"
                  >
                    <Pencil size={13} />
                  </button>
                  <button onClick={() => handleDeleteGoal(goal.id)} className="text-red-400 hover:text-red-300">
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>

              {/* Progress bar */}
              <div className="flex items-center gap-2 mb-2">
                <div className="flex-1 bg-slate-600 rounded-full h-2 overflow-hidden">
                  <div
                    className={`h-full transition-all ${getProgressColor(goal.progress_percent)}`}
                    style={{ width: `${Math.min(goal.progress_percent, 100)}%` }}
                  />
                </div>
                <span className="text-slate-300 text-xs font-mono">{goal.progress_percent.toFixed(0)}%</span>
              </div>

              {/* Amounts row */}
              <div className="flex justify-between text-xs text-slate-400 mb-1">
                <span>
                  <span className="text-emerald-400 font-medium">{fmt(goal.current_amount)}</span>
                  {' saved / '}
                  <span className="text-slate-300">{fmt(goal.target_amount)}</span>
                  {' target'}
                </span>
                <span className={`font-medium ${getPriorityColor(goal.priority)}`}>
                  {goal.priority.toUpperCase()}
                </span>
              </div>

              {/* Days remaining */}
              <div className="text-xs text-slate-500 mb-2">
                {goal.days_remaining > 0
                  ? `${goal.days_remaining} days left`
                  : goal.days_remaining === 0
                  ? 'Due today'
                  : `${Math.abs(goal.days_remaining)} days overdue`}
              </div>

              {/* Inline edit */}
              {editingId === goal.id && (
                <div className="mt-2 space-y-2">
                  <div className="flex gap-2">
                    <input
                      type="number"
                      value={editAmount}
                      onChange={(e) => setEditAmount(e.target.value)}
                      placeholder="Amount saved so far (₹)"
                      className="flex-1 bg-slate-600 text-white px-2 py-1.5 rounded text-xs"
                    />
                    <button
                      onClick={() => handleUpdateAmount(goal.id)}
                      className="bg-blue-600 hover:bg-blue-700 text-white px-3 py-1.5 rounded text-xs"
                    >
                      Update
                    </button>
                    <button
                      onClick={() => setEditingId(null)}
                      className="bg-slate-600 hover:bg-slate-700 text-white px-2 py-1.5 rounded text-xs"
                    >
                      ✕
                    </button>
                  </div>
                  {totalInvestment !== null && (
                    <button
                      onClick={() => handleUseInvestment(goal.id)}
                      className="w-full text-xs bg-emerald-800/40 hover:bg-emerald-700/50 border border-emerald-700/40 text-emerald-300 py-1.5 rounded flex items-center justify-center gap-1"
                    >
                      <TrendingUp size={12} />
                      Use current portfolio value ({fmt(totalInvestment)})
                    </button>
                  )}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
