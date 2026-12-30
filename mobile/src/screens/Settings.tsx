import React, { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import Constants from 'expo-constants';
import { useApp } from '../state/AppContext';
import { Btn, Card, Chip, ErrorBox, Field, Sub, Title } from '../components/ui';
import { WorkspaceSwitch } from './WorkspaceSwitch';
import { C } from '../theme';
import { ApiError, HttpBridgeApi } from '../api/client';

export function Settings() {
  const { session, serverUrl, saveServerUrl, signOut, setTab } = useApp();
  const [url, setUrl] = useState(serverUrl);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [switcher, setSwitcher] = useState(false);
  const demo = session?.mode === 'demo';

  const save = async () => {
    setBusy(true); setError(null); setNotice(null);
    try {
      const { insecure } = await saveServerUrl(url);
      setNotice(insecure
        ? 'Saved. Note: this is an http (unencrypted) local/LAN server — fine for testing on your own network, not for real client data.'
        : 'Server URL saved.');
    } catch (e) { setError(e instanceof Error ? e.message : 'That URL is not valid.'); }
    finally { setBusy(false); }
  };
  const test = async () => {
    setBusy(true); setError(null); setNotice(null);
    try {
      const { insecure } = await saveServerUrl(url);
      const probe = new HttpBridgeApi(url.trim().replace(/\/+$/, ''), session?.workspace.id ?? null, () => undefined);
      const h = await probe.health();
      setNotice(`Connected: ${h.detail}${insecure ? ' (http local/LAN — testing only)' : ''}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not reach that server. Check the URL and your connection.');
    } finally { setBusy(false); }
  };

  return (
    <ScrollView contentContainerStyle={{ padding: 20, paddingBottom: 36 }} keyboardShouldPersistTaps="handled">
      <Title>Settings</Title>
      <View style={{ height: 16 }} />
      {error ? <ErrorBox message={error} /> : null}
      {notice ? <Text style={s.notice}>{notice}</Text> : null}

      <Card style={{ marginBottom: 16 }}>
        <Title>Server</Title>
        <Sub>Your workspace server. Use https for a public server; http is allowed only for localhost/LAN testing.</Sub>
        <View style={{ height: 14 }} />
        <Field label="Server URL" value={url} onChangeText={setUrl} autoCapitalize="none"
          keyboardType="url" placeholder="https://api.yourserver.com" />
        <Btn label="Save server URL" onPress={save} busy={busy} />
        <View style={{ height: 10 }} />
        <Btn label="Test connection" kind="ghost" onPress={test} busy={busy} />
      </Card>

      {session ? (
        <Card style={{ marginBottom: 16 }}>
          <View style={s.rowBetween}>
            <Title>Account</Title>
            <Chip label={demo ? 'Demo — restricted' : 'Signed in'} tone={demo ? 'warn' : 'ok'} />
          </View>
          <Text style={s.line}>{session.user.name}</Text>
          <Text style={s.meta}>{session.user.email}</Text>
          <Text style={[s.line, { marginTop: 12 }]}>{session.workspace.name}</Text>
          <Text style={s.meta}>{session.workspace.company ?? ''} · {session.workspace.role}</Text>
          <View style={{ height: 14 }} />
          <Btn label="Switch workspace" kind="ghost" onPress={() => setSwitcher(true)} />
          <View style={{ height: 10 }} />
          <Btn label={demo ? 'Exit demo' : 'Sign out'} kind="danger"
            onPress={() => { void signOut().then(() => setTab('home')); }} />
          <WorkspaceSwitch open={switcher} onClose={() => setSwitcher(false)} />
        </Card>
      ) : (
        <Card style={{ marginBottom: 16 }}>
          <Title>Not signed in</Title>
          <Sub>Save your server URL above, then go back and sign in — or explore the restricted demo.</Sub>
          <View style={{ height: 14 }} />
          <Btn label="Back to sign in" onPress={() => setTab('home')} />
        </Card>
      )}

      <Card>
        <Title>Privacy & processing</Title>
        <Sub>Processing is shown only as Local or Cloud, per your workspace settings. Demo mode never uploads files, posts to Tally, pairs a real connector, or spends credits. Your sign-in token lives in the device keychain/keystore.</Sub>
        <Text style={[s.meta, { marginTop: 14 }]}>TallyBridge AI mobile v{Constants.expoConfig?.version ?? '0.1.0'}</Text>
      </Card>
    </ScrollView>
  );
}
const s = StyleSheet.create({
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 },
  line: { fontSize: 16, fontWeight: '800', color: C.ink },
  meta: { fontSize: 13.5, color: C.muted, marginTop: 3, textTransform: 'capitalize' },
  notice: { color: C.tealDark, fontWeight: '700', marginBottom: 14, lineHeight: 20 },
});
