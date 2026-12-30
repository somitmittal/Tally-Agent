import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { AppProvider, useApp } from './state/AppContext';
import type { Tab } from './types';
import { DemoBanner, Loading } from './components/ui';
import { Login } from './screens/Login';
import { Home } from './screens/Home';
import { Upload } from './screens/Upload';
import { Review } from './screens/Review';
import { Queue } from './screens/Queue';
import { Connectors } from './screens/Connectors';
import { Settings } from './screens/Settings';
import { C } from './theme';

const TABS: { key: Tab; label: string; glyph: string }[] = [
  { key: 'home', label: 'Home', glyph: '⌂' },
  { key: 'upload', label: 'Add', glyph: '＋' },
  { key: 'review', label: 'Review', glyph: '✓' },
  { key: 'queue', label: 'Queue', glyph: '☰' },
  { key: 'connectors', label: 'Tally', glyph: '⇌' },
  { key: 'settings', label: 'Settings', glyph: '⚙' },
];

function Shell() {
  const { ready, session, tab, setTab, signOut } = useApp();
  if (!ready) return <View style={s.center}><Loading label="Starting TallyBridge…" /></View>;
  if (!session) {
    // Logged-out users may still set the server URL before first sign-in.
    return tab === 'settings'
      ? <SafeAreaView style={s.root}><Settings /></SafeAreaView>
      : <Login />;
  }
  return (
    <SafeAreaView style={s.root} edges={['top', 'left', 'right']}>
      <StatusBar style="dark" />
      {session.mode === 'demo' ? <DemoBanner onExit={() => { void signOut(); }} /> : null}
      <View style={{ flex: 1 }}>
        {tab === 'home' ? <Home /> : tab === 'upload' ? <Upload /> : tab === 'review' ? <Review />
          : tab === 'queue' ? <Queue /> : tab === 'connectors' ? <Connectors /> : <Settings />}
      </View>
      <View style={s.tabBar}>
        {TABS.map(t => (
          <Pressable key={t.key} onPress={() => setTab(t.key)} accessibilityRole="button"
            accessibilityLabel={t.label} accessibilityState={{ selected: tab === t.key }} style={s.tabBtn}>
            <Text style={[s.tabGlyph, tab === t.key && s.tabActive]}>{t.glyph}</Text>
            <Text style={[s.tabLabel, tab === t.key && s.tabActive]}>{t.label}</Text>
          </Pressable>
        ))}
      </View>
    </SafeAreaView>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <AppProvider><Shell /></AppProvider>
    </SafeAreaProvider>
  );
}
const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: C.bg },
  center: { flex: 1, backgroundColor: C.bg, justifyContent: 'center' },
  tabBar: { flexDirection: 'row', backgroundColor: C.card, borderTopWidth: 1, borderTopColor: C.line, paddingBottom: 10, paddingTop: 8 },
  tabBtn: { flex: 1, alignItems: 'center', minHeight: 48, justifyContent: 'center' },
  tabGlyph: { fontSize: 20, color: C.muted, fontWeight: '800' },
  tabLabel: { fontSize: 11, color: C.muted, fontWeight: '700', marginTop: 2 },
  tabActive: { color: C.tealDark },
});
