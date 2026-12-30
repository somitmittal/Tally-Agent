import React, { useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { Btn, ErrorBox, Sub, Title } from '../components/ui';
import { C, R } from '../theme';
import { ApiError } from '../api/client';

export function WorkspaceSwitch({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { session, switchWorkspace } = useApp();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!session) return null;
  const pick = async (id: string) => {
    if (id === session.workspace.id) { onClose(); return; }
    setBusyId(id); setError(null);
    try { await switchWorkspace(id); onClose(); }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Could not switch workspace.'); }
    finally { setBusyId(null); }
  };
  return (
    <Modal visible={open} animationType="slide" transparent onRequestClose={onClose}>
      <View style={s.backdrop}>
        <View style={s.sheet}>
          <Title>Switch workspace</Title>
          <Sub>Data, credits and connectors are separate per workspace. Everyone in a workspace shares its state.</Sub>
          <View style={{ height: 14 }} />
          {error ? <ErrorBox message={error} /> : null}
          <ScrollView>
            {session.workspaces.map(w => (
              <Pressable key={w.id} onPress={() => { void pick(w.id); }} accessibilityRole="button"
                accessibilityLabel={`Switch to ${w.name}`}
                style={[s.row, w.id === session.workspace.id && s.rowActive]}>
                <View style={{ flex: 1 }}>
                  <Text style={s.name}>{w.name}</Text>
                  <Text style={s.meta}>{w.company ?? ''} · {w.role}</Text>
                </View>
                <Text style={s.mark}>{busyId === w.id ? '…' : w.id === session.workspace.id ? '✓ Current' : 'Switch'}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <View style={{ height: 14 }} />
          <Btn label="Cancel" kind="ghost" onPress={onClose} />
        </View>
      </View>
    </Modal>
  );
}
const s = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: 'rgba(11,31,58,0.55)', justifyContent: 'flex-end' },
  sheet: { backgroundColor: C.bg, borderTopLeftRadius: 26, borderTopRightRadius: 26, padding: 22, maxHeight: '82%' },
  row: { backgroundColor: C.card, borderWidth: 1.5, borderColor: C.line, borderRadius: R.card, padding: 16, marginBottom: 10, flexDirection: 'row', alignItems: 'center' },
  rowActive: { borderColor: C.teal },
  name: { fontSize: 16, fontWeight: '800', color: C.ink },
  meta: { fontSize: 13, color: C.muted, marginTop: 3, textTransform: 'capitalize' },
  mark: { color: C.tealDark, fontWeight: '800' },
});
