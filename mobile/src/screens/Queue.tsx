import React, { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { useAsync } from '../lib/useAsync';
import { Btn, Empty, ErrorBox, Loading, Sub, Title } from '../components/ui';
import { VoucherCard } from '../components/VoucherCard';
import { C } from '../theme';
import type { VoucherStatus } from '../types';

const TABS: { key: VoucherStatus; label: string }[] = [
  { key: 'pending', label: 'Pending' }, { key: 'completed', label: 'Completed' }, { key: 'rejected', label: 'Rejected' },
];

export function Queue() {
  const { api, session, setTab, refreshKey } = useApp();
  const [status, setStatus] = useState<VoucherStatus>('pending');
  const q = useAsync(() => api.vouchers(status), [api, status, refreshKey, session?.workspace.id]);
  return (
    <ScrollView contentContainerStyle={{ padding: 20, paddingBottom: 36 }}
      refreshControl={<RefreshControl refreshing={q.loading} onRefresh={q.reload} />}>
      <Title>Voucher queue</Title>
      <Sub>{status === 'pending' ? 'Drafts waiting for approval or a connector.'
        : status === 'completed' ? 'Approved and posted (demo items are marked sample).'
        : 'Drafts you rejected — they never posted.'}</Sub>
      <View style={s.segment}>
        {TABS.map(t => (
          <Pressable key={t.key} onPress={() => setStatus(t.key)} accessibilityRole="button"
            accessibilityState={{ selected: status === t.key }}
            style={[s.segBtn, status === t.key && s.segActive]}>
            <Text style={[s.segText, status === t.key && s.segTextActive]}>{t.label}</Text>
          </Pressable>
        ))}
      </View>
      {q.loading && !q.data ? <Loading />
        : q.error ? <ErrorBox message={q.error} onRetry={q.reload} />
        : !q.data || q.data.length === 0 ? (
          <Empty title={`No ${status} vouchers`} body={status === 'pending'
            ? 'New drafts from photos and files will land here.'
            : `Nothing here yet — ${status} vouchers will appear as you review drafts.`}
            action={status === 'pending' ? <Btn label="Add entry" onPress={() => setTab('upload')} /> : undefined} />
        ) : q.data.map(v => <VoucherCard key={v.id} v={v} demo={session?.mode === 'demo'} />)}
    </ScrollView>
  );
}
const s = StyleSheet.create({
  segment: { flexDirection: 'row', backgroundColor: C.chip, borderRadius: 14, padding: 4, marginVertical: 16 },
  segBtn: { flex: 1, paddingVertical: 11, borderRadius: 11, alignItems: 'center' },
  segActive: { backgroundColor: C.card },
  segText: { fontWeight: '700', color: C.muted },
  segTextActive: { color: C.navy },
});
