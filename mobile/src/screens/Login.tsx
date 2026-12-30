import React, { useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state/AppContext';
import { Btn, Card, ErrorBox, Field, Sub, Title } from '../components/ui';
import { C } from '../theme';
import { ApiError } from '../api/client';

export function Login() {
  const { signIn, enterDemo, serverUrl, setTab } = useApp();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) { setError('Enter a valid email address.'); return; }
    if (!password) { setError('Enter your password.'); return; }
    setBusy(true); setError(null);
    try { await signIn(email, password); }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Sign-in failed. Please try again.'); }
    finally { setBusy(false); }
  };

  return (
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1, backgroundColor: C.navy }}>
      <ScrollView contentContainerStyle={s.wrap} keyboardShouldPersistTaps="handled">
        <View style={s.logo}><Text style={s.logoText}>⇌</Text></View>
        <Text style={s.brand}>TallyBridge AI</Text>
        <Text style={s.tag}>Any accounting entry → a review-ready Tally voucher.{'\n'}You approve before anything posts.</Text>
        <Card style={{ marginTop: 26 }}>
          <Title>Sign in</Title>
          <View style={{ height: 8 }} />
          <Sub>Server: {serverUrl}</Sub>
          <View style={{ height: 16 }} />
          {error ? <ErrorBox message={error} /> : null}
          <Field label="Email" value={email} onChangeText={setEmail} autoCapitalize="none"
            keyboardType="email-address" autoComplete="email" placeholder="you@firm.com" />
          <Field label="Password" value={password} onChangeText={setPassword}
            secureTextEntry={!show} autoComplete="current-password" placeholder="••••••••"
            onSubmitEditing={submit} returnKeyType="go" />
          <Pressable onPress={() => setShow(v => !v)} accessibilityRole="button" style={{ marginBottom: 16 }}>
            <Text style={{ color: C.tealDark, fontWeight: '700' }}>{show ? 'Hide password' : 'Show password'}</Text>
          </Pressable>
          <Btn label="Sign in" onPress={submit} busy={busy} />
          <View style={{ height: 12 }} />
          <Btn label="Explore the demo — no sign-in" kind="amber" onPress={() => { void enterDemo(); }} />
          <Text style={s.demoNote}>Demo uses invented sample data only. Nothing uploads, posts to Tally, or costs credits.</Text>
          <Pressable onPress={() => setTab('settings')} accessibilityRole="button" style={{ marginTop: 14, alignItems: 'center' }}>
            <Text style={{ color: C.muted, fontWeight: '700' }}>Change server URL</Text>
          </Pressable>
        </Card>
        <Text style={s.foot}>Your token is kept in the device keychain/keystore, never in plain storage.</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}
const s = StyleSheet.create({
  wrap: { padding: 22, paddingTop: 64, paddingBottom: 40 },
  logo: { width: 62, height: 62, borderRadius: 18, backgroundColor: C.teal, alignItems: 'center', justifyContent: 'center' },
  logoText: { color: '#fff', fontSize: 32, fontWeight: '900' },
  brand: { color: '#fff', fontSize: 34, fontWeight: '900', marginTop: 18 },
  tag: { color: '#B9CBE4', fontSize: 16, lineHeight: 24, marginTop: 8 },
  demoNote: { color: C.muted, fontSize: 13, lineHeight: 18, marginTop: 12, textAlign: 'center' },
  foot: { color: '#7E93B4', fontSize: 12.5, textAlign: 'center', marginTop: 22, lineHeight: 18 },
});
