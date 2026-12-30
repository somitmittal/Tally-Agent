import React, { useState } from 'react';
import { RefreshControl, ScrollView, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { useAsync } from '../lib/useAsync';
import { Btn, Empty, ErrorBox, Loading, Sub, Title } from '../components/ui';
import { VoucherCard } from '../components/VoucherCard';
import { ApiError } from '../api/client';
import type { Voucher } from '../types';

export function Review() {
  const { api, session, setTab, refreshKey, bump } = useApp();
  const demo = session?.mode === 'demo';
  const q = useAsync(() => api.vouchers('pending'), [api, refreshKey, session?.workspace.id]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const act = (kind: 'approve' | 'reject') => async (v: Voucher) => {
    setError(null); setNotice(null);
    try {
      await (kind === 'approve' ? api.approve(v.id) : api.reject(v.id));
      setNotice(kind === 'approve'
        ? (demo ? 'Sample marked complete — nothing posted to Tally.' : 'Approved and queued for Tally.')
        : 'Draft rejected. Nothing posted.');
      bump(); q.reload();
    } catch (e) { setError(e instanceof ApiError ? e.message : 'That action failed. The draft is unchanged — try again.'); }
  };
  return (
    <ScrollView contentContainerStyle={{ padding: 20, paddingBottom: 36 }}
      refreshControl={<RefreshControl refreshing={q.loading} onRefresh={q.reload} />}>
      <Title>Review & approve</Title>
      <Sub>Nothing posts to Tally until you approve it here.{demo ? ' Demo approvals only change sample data.' : ''}</Sub>
      <View style={{ height: 16 }} />
      {error ? <ErrorBox message={error} /> : null}
      {notice ? <Text style={{ color: '#07806E', fontWeight: '700', marginBottom: 14 }}>{notice}</Text> : null}
      {q.loading && !q.data ? <Loading label="Loading drafts…" />
        : q.error ? <ErrorBox message={q.error} onRetry={q.reload} />
        : !q.data || q.data.length === 0 ? (
          <Empty title="All caught up" body="No drafts are waiting. Add a photo or file to create the next one."
            action={<Btn label="Add entry" onPress={() => setTab('upload')} />} />
        ) : q.data.map(v => (
          <VoucherCard key={v.id} v={v} demo={demo} onApprove={act('approve')} onReject={act('reject')} />
        ))}
    </ScrollView>
  );
}
