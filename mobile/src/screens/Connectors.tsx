import React, { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { useAsync } from '../lib/useAsync';
import { Btn, Card, Chip, Empty, ErrorBox, Field, Loading, Sub, Title } from '../components/ui';
import { C } from '../theme';
import { when } from '../lib/format';
import { ApiError } from '../api/client';
import type { ConnectorStatus } from '../types';

const DOT: Record<ConnectorStatus, string> = { online: C.teal, offline: '#9AA9BE', pairing: C.amber, error: C.danger };

export function Connectors() {
  const { api, session, refreshKey, bump } = useApp();
  const demo = session?.mode === 'demo';
  const q = useAsync(() => api.connectors(), [api, refreshKey, session?.workspace.id]);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const pair = async () => {
    if (code.trim().length < 6) { setError('Enter the 6-digit pairing code shown by the connector on your Tally computer.'); return; }
    setBusy(true); setError(null); setNotice(null);
    try {
      const c = await api.pairConnector(code);
      setNotice(demo ? `Sample connector “${c.name}” added. This is not a real Tally connection.`
                     : `Paired with ${c.name}. Approved vouchers can now reach ${c.company}.`);
      setCode(''); bump(); q.reload();
    } catch (e) { setError(e instanceof ApiError ? e.message : 'Pairing failed. Check the code and try again.'); }
    finally { setBusy(false); }
  };

  return (
    <ScrollView contentContainerStyle={{ padding: 20, paddingBottom: 36 }} keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={q.loading} onRefresh={q.reload} />}>
      <Title>Tally connectors</Title>
      <Sub>A connector runs on the computer where TallyPrime is open. It only receives vouchers you approved.</Sub>
      <View style={{ height: 16 }} />
      {error ? <ErrorBox message={error} /> : null}
      {notice ? <Text style={s.notice}>{notice}</Text> : null}
      {q.loading && !q.data ? <Loading label="Checking connectors…" />
        : q.error ? <ErrorBox message={q.error} onRetry={q.reload} />
        : !q.data || q.data.length === 0 ? (
          <Empty title="No connector paired yet" body="Install the connector on your Tally computer, then enter its pairing code below. Until then, approved vouchers wait safely in the queue." />
        ) : q.data.map(c => (
          <Card key={c.id} style={{ marginBottom: 14 }}>
            <View style={s.row}>
              <View style={[s.dot, { backgroundColor: DOT[c.status] }]} />
              <View style={{ flex: 1 }}>
                <Text style={s.name}>{c.name}</Text>
                <Text style={s.meta}>{c.company}</Text>
              </View>
              <Chip label={c.status} tone={c.status === 'online' ? 'ok' : c.status === 'error' ? 'bad' : 'warn'} />
            </View>
            <Text style={s.meta}>Last seen: {when(c.lastSeenAt)}{c.version ? ` · v${c.version}` : ''}</Text>
            {c.detail ? <Text style={s.meta}>{c.detail}</Text> : null}
            {c.status !== 'online' ? (
              <Text style={s.hint}>Check that the computer is on, TallyPrime is open with this company loaded, and the connector is running — then pull to refresh.</Text>
            ) : null}
          </Card>
        ))}
      <Card style={{ marginTop: 6 }}>
        <Title>Pair a connector</Title>
        <Sub>{demo
          ? 'Demo restriction: only the sample code 000000 works, and it creates a sample connector.'
          : '1. Open the connector on your Tally computer.  2. Read its 6-digit code.  3. Enter it here within 10 minutes.'}</Sub>
        <View style={{ height: 14 }} />
        <Field label="Pairing code" value={code} onChangeText={t => setCode(t.replace(/[^0-9]/g, '').slice(0, 6))}
          keyboardType="number-pad" placeholder="000000" maxLength={6} />
        <Btn label="Pair connector" onPress={pair} busy={busy} />
      </Card>
    </ScrollView>
  );
}
const s = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 10 },
  dot: { width: 13, height: 13, borderRadius: 99 },
  name: { fontSize: 16, fontWeight: '800', color: C.ink },
  meta: { fontSize: 13.5, color: C.muted, marginTop: 3, lineHeight: 19 },
  hint: { fontSize: 13.5, color: '#9A6206', lineHeight: 19, marginTop: 10 },
  notice: { color: C.tealDark, fontWeight: '700', marginBottom: 14, lineHeight: 20 },
});
