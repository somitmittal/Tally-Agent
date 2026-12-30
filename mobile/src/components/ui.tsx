import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View, type TextInputProps } from 'react-native';
import { C, R, shadow } from '../theme';

export function Btn({ label, onPress, kind = 'primary', busy, disabled }: {
  label: string; onPress: () => void; kind?: 'primary' | 'ghost' | 'danger' | 'amber';
  busy?: boolean; disabled?: boolean;
}) {
  const bg = kind === 'primary' ? C.teal : kind === 'danger' ? C.danger : kind === 'amber' ? C.amber : 'transparent';
  const fg = kind === 'ghost' ? C.navy : kind === 'amber' ? C.navy : '#fff';
  return (
    <Pressable onPress={onPress} disabled={busy || disabled} accessibilityRole="button" accessibilityLabel={label}
      style={({ pressed }) => [s.btn, { backgroundColor: bg, opacity: busy || disabled ? 0.55 : pressed ? 0.85 : 1 },
        kind === 'ghost' && s.btnGhost]}>
      {busy ? <ActivityIndicator color={fg} /> : <Text style={[s.btnText, { color: fg }]}>{label}</Text>}
    </Pressable>
  );
}

export const Card = ({ children, style }: { children: React.ReactNode; style?: object }) => (
  <View style={[s.card, style]}>{children}</View>
);
export const Title = ({ children }: { children: React.ReactNode }) => <Text style={s.title}>{children}</Text>;
export const Sub = ({ children }: { children: React.ReactNode }) => <Text style={s.sub}>{children}</Text>;
export const Chip = ({ label, tone = 'info' }: { label: string; tone?: 'info' | 'ok' | 'warn' | 'bad' }) => (
  <View style={[s.chip, { backgroundColor: tone === 'ok' ? C.okBg : tone === 'warn' ? C.warnBg : tone === 'bad' ? C.dangerBg : C.chip }]}>
    <Text style={[s.chipText, { color: tone === 'ok' ? C.tealDark : tone === 'warn' ? '#9A6206' : tone === 'bad' ? C.danger : C.navy }]}>{label}</Text>
  </View>
);

export function Field(props: TextInputProps & { label: string; error?: string }) {
  const { label, error, ...rest } = props;
  return (
    <View style={{ marginBottom: 14 }}>
      <Text style={s.label}>{label}</Text>
      <TextInput {...rest} placeholderTextColor={C.muted} style={[s.input, error ? { borderColor: C.danger } : null]} />
      {error ? <Text style={s.fieldError}>{error}</Text> : null}
    </View>
  );
}

export const ErrorBox = ({ message, onRetry }: { message: string; onRetry?: () => void }) => (
  <View style={s.errorBox} accessibilityRole="alert">
    <Text style={s.errorText}>{message}</Text>
    {onRetry ? <Pressable onPress={onRetry} accessibilityRole="button"><Text style={s.retry}>Try again</Text></Pressable> : null}
  </View>
);

export const Empty = ({ title, body, action }: { title: string; body: string; action?: React.ReactNode }) => (
  <Card style={{ alignItems: 'center', paddingVertical: 34 }}>
    <Text style={s.emptyGlyph}>◌</Text>
    <Text style={[s.title, { textAlign: 'center' }]}>{title}</Text>
    <Text style={[s.sub, { textAlign: 'center', marginTop: 6, marginBottom: action ? 16 : 0 }]}>{body}</Text>
    {action}
  </Card>
);

export const Loading = ({ label = 'Loading…' }: { label?: string }) => (
  <View style={{ alignItems: 'center', paddingVertical: 44 }}>
    <ActivityIndicator color={C.teal} size="large" />
    <Text style={[s.sub, { marginTop: 12 }]}>{label}</Text>
  </View>
);

export const DemoBanner = ({ onExit }: { onExit: () => void }) => (
  <View style={s.demoBanner} accessibilityRole="alert">
    <Text style={s.demoText}>DEMO MODE — sample data only. Nothing is uploaded, posted to Tally, or charged.</Text>
    <Pressable onPress={onExit} accessibilityRole="button" accessibilityLabel="Exit demo">
      <Text style={s.demoExit}>Exit demo</Text>
    </Pressable>
  </View>
);

const s = StyleSheet.create({
  btn: { borderRadius: R.btn, paddingVertical: 14, paddingHorizontal: 18, alignItems: 'center', justifyContent: 'center', minHeight: 50 },
  btnGhost: { borderWidth: 1.5, borderColor: C.line, backgroundColor: C.card },
  btnText: { fontSize: 16, fontWeight: '700' },
  card: { backgroundColor: C.card, borderRadius: R.card, padding: 18, borderWidth: 1, borderColor: C.line, ...shadow },
  title: { fontSize: 19, fontWeight: '800', color: C.ink },
  sub: { fontSize: 14, lineHeight: 20, color: C.muted },
  chip: { borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4, alignSelf: 'flex-start' },
  chipText: { fontSize: 12, fontWeight: '700' },
  label: { fontSize: 13, fontWeight: '700', color: C.ink, marginBottom: 7 },
  input: { backgroundColor: C.card, borderWidth: 1.5, borderColor: C.line, borderRadius: R.input, paddingHorizontal: 14, paddingVertical: 13, fontSize: 16, color: C.ink },
  fieldError: { color: C.danger, fontSize: 13, marginTop: 6 },
  errorBox: { backgroundColor: C.dangerBg, borderRadius: R.card, padding: 16, marginBottom: 14 },
  errorText: { color: C.danger, fontSize: 14, lineHeight: 20 },
  retry: { color: C.danger, fontWeight: '800', marginTop: 10, fontSize: 15 },
  emptyGlyph: { fontSize: 40, color: C.muted, marginBottom: 8 },
  demoBanner: { backgroundColor: C.amber, paddingHorizontal: 16, paddingVertical: 10, flexDirection: 'row', alignItems: 'center', gap: 12 },
  demoText: { flex: 1, color: C.navy, fontSize: 12.5, fontWeight: '700', lineHeight: 17 },
  demoExit: { color: C.navy, fontWeight: '900', textDecorationLine: 'underline' },
});
