import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import Constants from 'expo-constants';
import type { Session, Tab } from '../types';
import { HttpBridgeApi, type BridgeApi } from '../api/client';
import { DemoBridgeApi } from '../api/demo';
import { prefs, tokenStore } from '../storage/secure';
import { validateServerUrl } from '../lib/format';

interface AppState {
  ready: boolean;
  session: Session | null;
  api: BridgeApi;
  serverUrl: string;
  tab: Tab;
  setTab: (t: Tab) => void;
  signIn: (email: string, password: string) => Promise<void>;
  enterDemo: () => Promise<void>;
  signOut: () => Promise<void>;
  switchWorkspace: (id: string) => Promise<void>;
  saveServerUrl: (url: string) => Promise<{ insecure: boolean }>;
  refreshKey: number;
  bump: () => void;
}
const Ctx = createContext<AppState | null>(null);
export const useApp = (): AppState => {
  const v = useContext(Ctx);
  if (!v) throw new Error('useApp outside provider');
  return v;
};

const DEFAULT_URL = (Constants.expoConfig?.extra?.defaultServerUrl as string | undefined)
  ?? 'https://api.bridgeai.example';

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  const [serverUrl, setServerUrl] = useState(DEFAULT_URL);
  const [tab, setTab] = useState<Tab>('home');
  const [refreshKey, setRefreshKey] = useState(0);
  const apiRef = useRef<BridgeApi>(new DemoBridgeApi());

  const makeHttp = useCallback((url: string, ws: string | null) =>
    new HttpBridgeApi(url, ws, () => { setSession(null); void tokenStore.clear(); }), []);

  useEffect(() => {
    (async () => {
      const saved = await prefs.get('serverUrl');
      const url = saved ?? DEFAULT_URL;
      setServerUrl(url);
      const token = await tokenStore.get();
      if (token) {
        const api = makeHttp(url, await prefs.get('workspaceId'));
        try {
          const s = await api.me();
          apiRef.current = api; setSession(s);
        } catch { await tokenStore.clear(); /* expired/offline at launch: back to login, no silent demo */ }
      }
      setReady(true);
    })();
  }, [makeHttp]);

  const signIn = useCallback(async (email: string, password: string) => {
    const api = makeHttp(serverUrl, null);
    const s = await api.login(email, password);
    apiRef.current = api; setSession(s); setTab('home');
    await prefs.set('workspaceId', s.workspace.id);
  }, [makeHttp, serverUrl]);

  const enterDemo = useCallback(async () => {
    const api = new DemoBridgeApi();
    apiRef.current = api; setSession(await api.me()); setTab('home');
  }, []);

  const signOut = useCallback(async () => {
    await apiRef.current.logout().catch(() => undefined);
    await prefs.remove('workspaceId');
    setSession(null); setTab('home');
  }, []);

  const switchWorkspace = useCallback(async (id: string) => {
    const w = await apiRef.current.selectWorkspace(id);
    setSession(prev => (prev ? { ...prev, workspace: w } : prev));
    if (session?.mode === 'live') await prefs.set('workspaceId', id);
    setRefreshKey(k => k + 1);
  }, [session?.mode]);

  const saveServerUrl = useCallback(async (raw: string) => {
    const { url, insecure } = validateServerUrl(raw);
    setServerUrl(url); await prefs.set('serverUrl', url);
    if (session?.mode === 'live') apiRef.current = makeHttp(url, session.workspace.id);
    return { insecure };
  }, [makeHttp, session]);

  const value = useMemo<AppState>(() => ({
    ready, session, api: apiRef.current, serverUrl, tab, setTab,
    signIn, enterDemo, signOut, switchWorkspace, saveServerUrl,
    refreshKey, bump: () => setRefreshKey(k => k + 1),
  }), [ready, session, serverUrl, tab, signIn, enterDemo, signOut, switchWorkspace, saveServerUrl, refreshKey]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
