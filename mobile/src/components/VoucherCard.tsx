import React, { useState } from 'react';
import { Alert, Platform, StyleSheet, Text, View } from 'react-native';
import type { Voucher } from '../types';
import { Btn, Card, Chip } from './ui';
import { C } from '../theme';
import { inr, isBalanced, when } from '../lib/format';

export function VoucherCard({ v, demo, onApprove, onReject }: {
  v: Voucher; demo: boolean;
  onApprove?: (v: Voucher) => Promise<void>; onReject?: (v: Voucher) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<'a' | 'r' | null>(null);
  const balanced = isBalanced(v.entries);
  const act = async (kind: 'a' | 'r') => {
    const fn = kind === 'a' ? onApprove : onReject;
    if (!fn) return;
    const run = async () => { setBusy(kind); try { await fn(v); } finally { setBusy(null); } };
    const msg = kind === 'a'
      ? (demo ? 'Demo only: this marks the sample complete. Nothing posts to Tally.'
              : 'Approve and queue this voucher for Tally? It posts as a reviewable entry through your connector.')
      : 'Reject this draft? It will not post to Tally.';
    if (Platform.OS === 'web') { if (window.confirm(msg)) await run(); return; }
    Alert.alert(kind === 'a' ? 'Approve voucher?' : 'Reject voucher?', msg, [
      { text: 'Cancel', style: 'cancel' },
      { text: kind === 'a' ? 'Approve' : 'Reject', style: kind === 'a' ? 'default' : 'destructive', onPress: () => { void run(); } },
    ]);
  };
  return (
    <Card style={{ marginBottom: 14 }}>
      <View style={s.top}>
        <View style={{ flex: 1 }}>
          <Text style={s.party} numberOfLines={2}>{v.party}</Text>
          <Text style={s.meta}>{v.type} · {v.date} · {v.source}</Text>
        </View>
        <Text style={s.amount}>{inr(v.amount)}</Text>
      </View>
      <Text style={s.narration}>{v.narration}</Text>
      <View style={s.chips}>
        <Chip label={v.status} tone={v.status === 'completed' ? 'ok' : v.status === 'rejected' || v.status === 'failed' ? 'bad' : 'warn'} />
        <Chip label={balanced ? 'Balanced ✓' : 'Not balanced'} tone={balanced ? 'ok' : 'bad'} />
        {v.confidence != null ? <Chip label={`${Math.round(v.confidence * 100)}% match`} /> : null}
        {demo ? <Chip label="Sample" tone="warn" /> : null}
      </View>
      {v.error ? <Text style={s.err}>{v.error}</Text> : null}
      {v.tallyRef ? <Text style={s.meta}>Tally ref: {v.tallyRef} · {when(v.createdAt)}</Text> : null}
      <View style={{ height: 12 }} />
      <Btn label={open ? 'Hide ledger entries' : 'Show ledger entries'} kind="ghost" onPress={() => setOpen(o => !o)} />
      {open ? (
        <View style={s.entries}>
          {v.entries.map((e, i) => (
            <View key={i} style={s.entryRow}>
              <Text style={s.entryLedger}>{e.debit > 0 ? 'Dr' : 'Cr'}  {e.ledger}</Text>
              <Text style={s.entryAmt}>{inr(e.debit > 0 ? e.debit : e.credit)}</Text>
            </View>
          ))}
        </View>
      ) : null}
      {v.status === 'pending' && onApprove && onReject ? (
        <View style={s.actions}>
          <View style={{ flex: 1 }}><Btn label="Reject" kind="danger" busy={busy === 'r'} onPress={() => { void act('r'); }} /></View>
          <View style={{ flex: 1.4 }}>
            <Btn label={demo ? 'Approve (demo)' : 'Approve'} busy={busy === 'a'} disabled={!balanced}
              onPress={() => { void act('a'); }} />
          </View>
        </View>
      ) : null}
      {v.status === 'pending' && !balanced ? <Text style={s.err}>Debits and credits do not balance, so approval is blocked. Fix it on the web or reject this draft.</Text> : null}
    </Card>
  );
}
const s = StyleSheet.create({
  top: { flexDirection: 'row', gap: 12, alignItems: 'flex-start' },
  party: { fontSize: 17, fontWeight: '800', color: C.ink },
  meta: { fontSize: 13, color: C.muted, marginTop: 4, textTransform: 'capitalize' },
  amount: { fontSize: 18, fontWeight: '900', color: C.ink },
  narration: { fontSize: 14, color: C.muted, lineHeight: 20, marginTop: 10 },
  chips: { flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginTop: 12 },
  err: { color: C.danger, fontSize: 13.5, lineHeight: 19, marginTop: 10 },
  entries: { marginTop: 12, borderTopWidth: 1, borderTopColor: C.line },
  entryRow: { flexDirection: 'row', justifyContent: 'space-between', gap: 12, paddingVertical: 9, borderBottomWidth: 1, borderBottomColor: C.line },
  entryLedger: { flex: 1, fontSize: 14, color: C.ink },
  entryAmt: { fontSize: 14, fontWeight: '700', color: C.ink },
  actions: { flexDirection: 'row', gap: 12, marginTop: 14 },
});
