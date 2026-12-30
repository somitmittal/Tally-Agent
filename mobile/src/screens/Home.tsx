import React, { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { useAsync } from '../lib/useAsync';
import { Btn, Card, Chip, Empty, ErrorBox, Loading, Sub, Title } from '../components/ui';
import { WorkspaceSwitch } from './WorkspaceSwitch';
import { C } from '../theme';

export function Home() {
  const { api, session, setTab, refreshKey } = useApp();
  const [switcher, setSwitcher] = useState(false);
  const credits = useAsync(() => api.credits(), [api, refreshKey, session?.workspace.id]);
  const pending = useAsync(() => api.vouchers('pending'), [api, refreshKey, session?.workspace.id]);
  const connectors = useAsync(() => api.connectors(), [api, refreshKey, session?.workspace.id]);
  const online = (connectors.data ?? []).filter(c => c.status === 'online').length;
  const reloadAll = () => { credits.reload(); pending.reload(); connectors.reload(); };
  const cr = credits.data;
  const pct = cr && cr.balance + cr.usedThisMonth > 0
    ? Math.round((cr.usedThisMonth / (cr.balance + cr.usedThisMonth)) * 100) : 0;

  return (
    <ScrollView contentContainerStyle={s.wrap}
      refreshControl={<RefreshControl refreshing={credits.loading} onRefresh={reloadAll} />}>
      <Text style={s.hello}>Namaste, {session?.user.name ?? ''}</Text>
      <Pressable onPress={() => setSwitcher(true)} accessibilityRole="button" accessibilityLabel="Switch workspace" style={s.wsRow}>
        <Text style={s.ws}>{session?.workspace.name} · {session?.workspace.company ?? ''}</Text>
        <Text style={s.switch}>Switch ▾</Text>
      </Pressable>
      <WorkspaceSwitch open={switcher} onClose={() => setSwitcher(false)} />

      {credits.loading && !cr ? <Loading label="Loading credits…" /> : credits.error ? (
        <ErrorBox message={credits.error} onRetry={credits.reload} />
      ) : cr ? (
        <View style={s.hero}>
          <View style={s.heroRow}>
            <Text style={s.heroLabel}>{session?.mode === 'demo' ? 'Demo credits (fictional)' : 'Credits left'}</Text>
            <Chip label={cr.plan} tone="warn" />
          </View>
          <Text style={s.heroNum}>{cr.balance.toLocaleString('en-IN')}</Text>
          <Text style={s.heroSub}>{cr.usedThisMonth.toLocaleString('en-IN')} used this month
            {cr.paymentsLive === false ? ' · Payments not live yet' : ''}</Text>
          <View style={s.bar}><View style={[s.barFill, { width: `${Math.min(100, pct)}%` }]} /></View>
          {cr.balance <= 0 ? <Text style={s.heroWarn}>No credits left — uploads will pause until you top up on the web.</Text> : null}
        </View>
      ) : null}

      <View style={s.grid}>
        <Pressable style={s.tile} onPress={() => setTab('upload')} accessibilityRole="button">
          <Text style={s.tileGlyph}>＋</Text><Text style={s.tileTitle}>Add entry</Text>
          <Text style={s.tileSub}>Photo, PDF, Excel or CSV</Text>
        </Pressable>
        <Pressable style={s.tile} onPress={() => setTab('review')} accessibilityRole="button">
          <Text style={s.tileGlyph}>✓</Text><Text style={s.tileTitle}>Review{pending.data ? ` (${pending.data.length})` : ''}</Text>
          <Text style={s.tileSub}>Approve before posting</Text>
        </Pressable>
      </View>

      <Card>
        <View style={s.rowBetween}>
          <Title>Tally connector</Title>
          <Chip label={connectors.data ? `${online} online` : '—'} tone={online > 0 ? 'ok' : 'warn'} />
        </View>
        <Sub>{online > 0
          ? 'Approved vouchers can reach Tally through your paired computer.'
          : 'No connector is online. Approved vouchers will wait safely in the queue.'}</Sub>
        <View style={{ height: 12 }} />
        <Btn label={online > 0 ? 'View connectors' : 'Pair a connector'} kind="ghost" onPress={() => setTab('connectors')} />
      </Card>

      <View style={{ height: 16 }} />
      {pending.error ? <ErrorBox message={pending.error} onRetry={pending.reload} />
        : pending.data && pending.data.length === 0 ? (
          <Empty title="Nothing waiting for review" body="Upload a photo or file and the draft voucher will appear here for your approval."
            action={<Btn label="Add your first entry" onPress={() => setTab('upload')} />} />
        ) : pending.data ? (
          <Card>
            <Title>Waiting for your approval</Title>
            {pending.data.slice(0, 3).map(v => (
              <Pressable key={v.id} onPress={() => setTab('review')} accessibilityRole="button" style={s.miniRow}>
                <Text style={s.miniParty} numberOfLines={1}>{v.party}</Text>
                <Text style={s.miniAmt}>₹{v.amount.toLocaleString('en-IN')}</Text>
              </Pressable>
            ))}
          </Card>
        ) : null}
    </ScrollView>
  );
}
const s = StyleSheet.create({
  wrap: { padding: 20, paddingBottom: 36 },
  hello: { fontSize: 26, fontWeight: '900', color: C.ink },
  wsRow: { flexDirection: 'row', alignItems: 'center', gap: 10, marginTop: 6, marginBottom: 18 },
  ws: { fontSize: 15, color: C.muted, flexShrink: 1 },
  switch: { color: C.tealDark, fontWeight: '800' },
  hero: { backgroundColor: C.navy, borderRadius: 22, padding: 22, marginBottom: 16 },
  heroRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  heroLabel: { color: '#B9CBE4', fontSize: 14, fontWeight: '700' },
  heroNum: { color: '#fff', fontSize: 46, fontWeight: '900', marginTop: 8 },
  heroSub: { color: '#B9CBE4', fontSize: 14, marginTop: 4 },
  heroWarn: { color: C.amber, fontSize: 14, fontWeight: '700', marginTop: 12 },
  bar: { height: 8, borderRadius: 99, backgroundColor: '#24395E', marginTop: 16, overflow: 'hidden' },
  barFill: { height: 8, borderRadius: 99, backgroundColor: C.amber },
  grid: { flexDirection: 'row', gap: 14, marginBottom: 16 },
  tile: { flex: 1, backgroundColor: C.card, borderRadius: 18, borderWidth: 1, borderColor: C.line, padding: 18, minHeight: 118 },
  tileGlyph: { fontSize: 26, color: C.teal, fontWeight: '900' },
  tileTitle: { fontSize: 17, fontWeight: '800', color: C.ink, marginTop: 8 },
  tileSub: { fontSize: 13, color: C.muted, marginTop: 3, lineHeight: 18 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 },
  miniRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 12, borderTopWidth: 1, borderTopColor: C.line, gap: 12 },
  miniParty: { flex: 1, fontSize: 15, color: C.ink, fontWeight: '600' },
  miniAmt: { fontSize: 15, fontWeight: '800', color: C.ink },
});
