import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, RefreshControl, ScrollView, StatusBar, StyleSheet,
  Text, TouchableOpacity, View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as Haptics from 'expo-haptics';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { analyticsAPI, scannerAPI } from '../lib/api';
import { Colors, Radius, Spacing } from '../lib/theme';
import { EmptyState, GlassCard, LoadingSpinner, ScreenHeader, Tag } from '../components/ui';

export default function StrategiesScreen() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [strategies, setStrategies] = useState<any[]>([]);
  const [pnlData, setPnlData] = useState<any[]>([]);

  const load = useCallback(async () => {
    try {
      const [stratRes, pnlRes] = await Promise.allSettled([
        scannerAPI.listStrategies(),
        analyticsAPI.getStrategyPnL(),
      ]);
      if (stratRes.status === 'fulfilled') {
        const data = stratRes.value.data;
        setStrategies(
          Array.isArray(data) ? data :
          Array.isArray(data?.strategies) ? data.strategies :
          data?.items || []
        );
      }
      if (pnlRes.status === 'fulfilled') {
        const d = pnlRes.value.data;
        setPnlData(Array.isArray(d) ? d : d?.strategies || []);
      }
    } catch {}
    setLoading(false);
    setRefreshing(false);
  }, []);

  useEffect(() => { load(); }, [load]);

  const onRefresh = () => {
    setRefreshing(true);
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light);
    load();
  };

  const pnlMap = React.useMemo(() => {
    const m: Record<string, any> = {};
    for (const p of pnlData) {
      const key = p.strategy_name || p.name || p.strategy;
      if (key) m[key] = p;
    }
    return m;
  }, [pnlData]);

  const totalPnL = pnlData.reduce((s, p) => s + (p.total_pnl || p.pnl || 0), 0);
  const activeCount = strategies.filter((s) => s.is_active).length;

  if (loading) return <View style={styles.root}><LoadingSpinner /></View>;

  return (
    <View style={styles.root}>
      <StatusBar barStyle="light-content" />
      <SafeAreaView edges={['top']} style={styles.safe}>
        <ScreenHeader
          title="Strategies"
          subtitle={`${strategies.length} strategies · ${activeCount} active`}
          badge={<Tag label="SCANNER" color={Colors.accent} bg={Colors.accentSoft} />}
        />

        <ScrollView
          contentContainerStyle={styles.scroll}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={Colors.accent} />}
          showsVerticalScrollIndicator={false}
        >
          {/* Summary row */}
          <View style={styles.summaryRow}>
            <GlassCard style={styles.summaryCard}>
              <Text style={styles.summaryLabel}>Total</Text>
              <Text style={styles.summaryValue}>{strategies.length}</Text>
            </GlassCard>
            <GlassCard style={styles.summaryCard}>
              <Text style={styles.summaryLabel}>Active</Text>
              <Text style={[styles.summaryValue, { color: Colors.green }]}>{activeCount}</Text>
            </GlassCard>
            <GlassCard style={styles.summaryCard}>
              <Text style={styles.summaryLabel}>P&L</Text>
              <Text style={[styles.summaryValue, { color: totalPnL >= 0 ? Colors.green : Colors.red, fontSize: 14 }]}>
                {totalPnL >= 0 ? '+' : ''}₹{Math.abs(totalPnL).toLocaleString('en-IN', { maximumFractionDigits: 0 })}
              </Text>
            </GlassCard>
          </View>

          {/* Quick nav */}
          <View style={styles.navRow}>
            <TouchableOpacity
              style={styles.navBtn}
              onPress={() => router.push('/scanner')}
              activeOpacity={0.8}
            >
              <Ionicons name="scan-outline" size={16} color={Colors.accent} />
              <Text style={styles.navBtnText}>Run Scanner</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={styles.navBtn}
              onPress={() => router.push('/strategyPnl')}
              activeOpacity={0.8}
            >
              <Ionicons name="bar-chart-outline" size={16} color={Colors.green} />
              <Text style={[styles.navBtnText, { color: Colors.green }]}>Strategy P&L</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={styles.navBtn}
              onPress={() => router.push('/backtest')}
              activeOpacity={0.8}
            >
              <Ionicons name="time-outline" size={16} color={Colors.amber} />
              <Text style={[styles.navBtnText, { color: Colors.amber }]}>Backtest</Text>
            </TouchableOpacity>
          </View>

          <Text style={styles.sectionTitle}>All Strategies</Text>

          {strategies.length === 0 ? (
            <EmptyState
              icon="📋"
              title="No Strategies"
              subtitle="Create scanner strategies from the web dashboard or Scanner tab."
            />
          ) : (
            strategies.map((s) => {
              const pnl = pnlMap[s.name];
              const stratPnL = pnl ? (pnl.total_pnl || pnl.pnl || 0) : null;
              return (
                <TouchableOpacity
                  key={s.id}
                  activeOpacity={0.9}
                  onPress={() => {
                    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light);
                    router.push('/scanner');
                  }}
                >
                  <GlassCard style={styles.stratCard}>
                    <View style={styles.stratTop}>
                      <View style={styles.stratLeft}>
                        <Text style={styles.stratName}>{s.name}</Text>
                        <Text style={styles.stratMeta}>
                          {s.timeframe} · {s.universe} · {s.direction || 'BUY'}
                        </Text>
                      </View>
                      <View style={styles.stratRight}>
                        <Tag
                          label={s.is_active ? 'ACTIVE' : 'PAUSED'}
                          color={s.is_active ? Colors.green : Colors.textSecondary}
                          bg={s.is_active ? Colors.greenBg : Colors.bgGlassStrong}
                        />
                        {stratPnL !== null && (
                          <Text style={[styles.stratPnL, { color: stratPnL >= 0 ? Colors.green : Colors.red }]}>
                            {stratPnL >= 0 ? '+' : ''}₹{Math.abs(stratPnL).toLocaleString('en-IN', { maximumFractionDigits: 0 })}
                          </Text>
                        )}
                      </View>
                    </View>
                    <View style={styles.stratFooter}>
                      <Text style={styles.stratSignals}>{s.last_signal_count || 0} signals</Text>
                      {s.auto_scan_enabled && (
                        <Tag label="AUTO" color={Colors.amber} bg={Colors.amberBg} />
                      )}
                      <Ionicons name="chevron-forward" size={14} color={Colors.textMuted} />
                    </View>
                  </GlassCard>
                </TouchableOpacity>
              );
            })
          )}

          <View style={{ height: 100 }} />
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: Colors.bg },
  safe: { flex: 1 },
  scroll: { padding: Spacing.lg, flexGrow: 1 },
  summaryRow: { flexDirection: 'row', gap: 8, marginBottom: Spacing.md },
  summaryCard: { flex: 1, alignItems: 'center', paddingVertical: 12 },
  summaryLabel: { fontSize: 11, color: Colors.textMuted, textTransform: 'uppercase', letterSpacing: 0.6 },
  summaryValue: { fontSize: 18, fontWeight: '700', color: Colors.textPrimary, marginTop: 4 },
  navRow: { flexDirection: 'row', gap: 8, marginBottom: Spacing.lg },
  navBtn: {
    flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center',
    gap: 6, paddingVertical: 10, borderRadius: Radius.md,
    borderWidth: 1, borderColor: Colors.border, backgroundColor: Colors.bgGlass,
  },
  navBtnText: { fontSize: 12, fontWeight: '700', color: Colors.accent },
  sectionTitle: { fontSize: 18, fontWeight: '700', color: Colors.textPrimary, marginBottom: 10 },
  stratCard: { marginBottom: 10 },
  stratTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start' },
  stratLeft: { flex: 1, paddingRight: 12 },
  stratName: { fontSize: 15, fontWeight: '700', color: Colors.textPrimary },
  stratMeta: { fontSize: 12, color: Colors.textMuted, marginTop: 3 },
  stratRight: { alignItems: 'flex-end', gap: 4 },
  stratPnL: { fontSize: 13, fontWeight: '700', marginTop: 4 },
  stratFooter: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 10 },
  stratSignals: { fontSize: 12, color: Colors.textSecondary, fontWeight: '600' },
});
