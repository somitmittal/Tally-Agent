import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import AsyncStorage from '@react-native-async-storage/async-storage';

/**
 * Token storage abstraction.
 * Native: OS keychain/keystore via expo-secure-store. Web preview: memory only
 * (never localStorage — a token there is readable by any script on the page).
 * Non-secret prefs (server URL, workspace id) go to AsyncStorage.
 */
let webToken: string | null = null;
const TOKEN_KEY = 'tb.accessToken';
const REFRESH_KEY = 'tb.refreshToken';

export const tokenStore = {
  async get(): Promise<string | null> {
    if (Platform.OS === 'web') return webToken;
    try { return await SecureStore.getItemAsync(TOKEN_KEY); } catch { return null; }
  },
  async set(token: string, refresh?: string): Promise<void> {
    if (Platform.OS === 'web') { webToken = token; return; }
    await SecureStore.setItemAsync(TOKEN_KEY, token);
    if (refresh) await SecureStore.setItemAsync(REFRESH_KEY, refresh);
  },
  async clear(): Promise<void> {
    webToken = null;
    if (Platform.OS === 'web') return;
    await SecureStore.deleteItemAsync(TOKEN_KEY).catch(() => undefined);
    await SecureStore.deleteItemAsync(REFRESH_KEY).catch(() => undefined);
  },
};

export const prefs = {
  get: (k: string) => AsyncStorage.getItem('tb.' + k).catch(() => null),
  set: (k: string, v: string) => AsyncStorage.setItem('tb.' + k, v).catch(() => undefined),
  remove: (k: string) => AsyncStorage.removeItem('tb.' + k).catch(() => undefined),
};
