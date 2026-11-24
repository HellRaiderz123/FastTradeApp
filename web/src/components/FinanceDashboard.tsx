import { Transaction } from "../pages/FinanceTracker";
import {
  PieChart, Pie, Cell, Tooltip, ResponsiveContainer,
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Legend,
} from "recharts";

const COLORS = ["#4ade80", "#60a5fa", "#fbbf24", "#f87171", "#a78bfa", "#fb923c", "#34d399", "#e879f9"];

interface Props {
  transactions: Transaction[];
}

const fmt = (v: number) => `₹${v.toLocaleString("en-IN")}`;

const StatCard = ({
  label, value, color, sub,
}: {
  label: string; value: string; color: string; sub?: string;
}) => (
  <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
    <p className="text-xs text-slate-400 mb-1">{label}</p>
    <p className={`font-bold text-xl ${color}`}>{value}</p>
    {sub && <p className="text-xs text-slate-500 mt-1">{sub}</p>}
  </div>
);

export default function FinanceDashboard({ transactions }: Props) {
  const totalDebit  = transactions.reduce((s, t) => s + (t.debit  || 0), 0);
  const totalCredit = transactions.reduce((s, t) => s + (t.credit || 0), 0);
  const netBalance  = totalCredit - totalDebit;
  const savingsRate = totalCredit > 0 ? ((totalCredit - totalDebit) / totalCredit) * 100 : 0;

  const days = new Set(transactions.map(t => t.date)).size || 1;
  const avgDailySpend = Math.round(totalDebit / days);

  const largest = transactions.reduce(
    (max, t) => (t.debit > max.debit ? t : max),
    { debit: 0, particulars: "" } as Transaction,
  );

  // ---- Category Aggregation ----
  const categoryMap: Record<string, number> = {};
  transactions.forEach(t => {
    if (t.debit > 0) categoryMap[t.category] = (categoryMap[t.category] || 0) + t.debit;
  });
  const pieData = Object.entries(categoryMap)
    .sort((a, b) => b[1] - a[1])
    .map(([name, value]) => ({ name, value }));

  // ---- Monthly Bar Chart ----
  const monthlyMap: Record<string, { income: number; spend: number }> = {};
  transactions.forEach(t => {
    const m = t.date.slice(0, 7);
    if (!monthlyMap[m]) monthlyMap[m] = { income: 0, spend: 0 };
    monthlyMap[m].income += t.credit || 0;
    monthlyMap[m].spend  += t.debit  || 0;
  });
  const barData = Object.entries(monthlyMap)
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(-6)
    .map(([month, v]) => ({
      month: new Date(month + "-01").toLocaleString("default", { month: "short", year: "2-digit" }),
      Income: Math.round(v.income),
      Spend:  Math.round(v.spend),
    }));

  return (
    <div className="space-y-4">
      {/* KPI ROW */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
        <StatCard label="Total Spend"     value={fmt(totalDebit)}      color="text-red-400" />
        <StatCard label="Total Income"    value={fmt(totalCredit)}     color="text-green-400" />
        <StatCard
          label="Net Balance"
          value={fmt(netBalance)}
          color={netBalance >= 0 ? "text-green-300" : "text-red-300"}
        />
        <StatCard
          label="Savings Rate"
          value={`${savingsRate.toFixed(1)}%`}
          color={savingsRate >= 20 ? "text-emerald-400" : savingsRate >= 0 ? "text-yellow-400" : "text-red-400"}
          sub={savingsRate >= 20 ? "On track 🎯" : savingsRate >= 0 ? "Could be better" : "Overspending ⚠️"}
        />
        <StatCard label="Avg Daily Spend" value={fmt(avgDailySpend)}   color="text-yellow-400" />
        <StatCard
          label="Largest Expense"
          value={fmt(largest.debit)}
          color="text-orange-400"
          sub={largest.particulars ? largest.particulars.slice(0, 22) : "—"}
        />
      </div>

      {/* CHARTS ROW */}
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-4">
        {/* Monthly Bar Chart */}
        <div className="lg:col-span-3 bg-slate-900 border border-slate-800 rounded-xl p-4">
          <h3 className="text-sm font-medium text-slate-300 mb-3">Monthly Income vs Spend</h3>
          {barData.length === 0 ? (
            <p className="text-slate-500 text-sm text-center py-12">No data available</p>
          ) : (
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={barData} barCategoryGap="30%">
                  <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                  <XAxis dataKey="month" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis tickFormatter={(v) => `₹${(v / 1000).toFixed(0)}k`} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <Tooltip formatter={(v: number) => fmt(v)} contentStyle={{ background: "#1e293b", border: "1px solid #334155" }} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="Income" fill="#4ade80" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="Spend"  fill="#f87171" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* Donut + Legend */}
        <div className="lg:col-span-2 bg-slate-900 border border-slate-800 rounded-xl p-4">
          <h3 className="text-sm font-medium text-slate-300 mb-3">Spending by Category</h3>
          {pieData.length === 0 ? (
            <p className="text-slate-500 text-sm text-center py-12">No spending data available</p>
          ) : (
            <div className="flex gap-3 items-center">
              <div className="h-48 w-48 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie data={pieData} dataKey="value" nameKey="name" innerRadius={55} outerRadius={80} paddingAngle={2}>
                      {pieData.map((_, i) => (
                        <Cell key={i} fill={COLORS[i % COLORS.length]} />
                      ))}
                    </Pie>
                    <Tooltip formatter={(v: number) => fmt(v)} contentStyle={{ background: "#1e293b", border: "1px solid #334155" }} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              {/* Legend */}
              <div className="flex-1 space-y-1.5 overflow-y-auto max-h-48">
                {pieData.map((entry, i) => (
                  <div key={entry.name} className="flex items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ background: COLORS[i % COLORS.length] }} />
                      <span className="text-slate-300 truncate">{entry.name}</span>
                    </div>
                    <span className="text-slate-400 font-mono shrink-0">{fmt(entry.value)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
