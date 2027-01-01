import React, { useState } from 'react';
import { Image, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import * as DocumentPicker from 'expo-document-picker';
import { useApp } from '../state/AppContext';
import type { UploadFile } from '../types';
import { Btn, Card, Chip, ErrorBox, Field, Sub, Title } from '../components/ui';
import { C } from '../theme';
import { ApiError } from '../api/client';

const MAX_MB = 25;

export function Upload() {
  const { api, session, setTab, bump } = useApp();
  const [file, setFile] = useState<UploadFile | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [passwordNeeded, setPasswordNeeded] = useState(false);
  const [filePassword, setFilePassword] = useState('');
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const isImage = file?.mimeType.startsWith('image/');

  const accept = (f: UploadFile) => {
    setDone(null); setError(null);
    setPasswordNeeded(false); setFilePassword(''); setPasswordError(null);
    if (f.size && f.size > MAX_MB * 1024 * 1024) { setError(`That file is over ${MAX_MB} MB. Please choose a smaller file or a clearer, cropped photo.`); return; }
    setFile(f);
  };
  const fromCamera = async () => {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) { setError('Camera permission was denied. You can allow it in system Settings, or choose a photo/file instead.'); return; }
    const r = await ImagePicker.launchCameraAsync({ quality: 0.85 });
    const a = r.assets?.[0];
    if (!r.canceled && a) accept({ uri: a.uri, name: a.fileName ?? 'photo.jpg', mimeType: a.mimeType ?? 'image/jpeg', size: a.fileSize });
  };
  const fromLibrary = async () => {
    const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!perm.granted) { setError('Photo permission was denied. You can allow it in system Settings, or take a photo instead.'); return; }
    const r = await ImagePicker.launchImageLibraryAsync({ quality: 0.85, mediaTypes: ['images'] });
    const a = r.assets?.[0];
    if (!r.canceled && a) accept({ uri: a.uri, name: a.fileName ?? 'image.jpg', mimeType: a.mimeType ?? 'image/jpeg', size: a.fileSize });
  };
  const fromFiles = async () => {
    const r = await DocumentPicker.getDocumentAsync({
      type: ['application/pdf', 'text/csv', 'application/vnd.ms-excel',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'image/*'],
      copyToCacheDirectory: true,
    });
    const a = r.assets?.[0];
    if (!r.canceled && a) accept({ uri: a.uri, name: a.name, mimeType: a.mimeType ?? 'application/octet-stream', size: a.size });
  };
  const submit = async (passwordOverride?: string) => {
    if (!file) return;
    const pw = passwordOverride !== undefined ? passwordOverride : (filePassword || undefined);
    setBusy(true); setError(null); setPasswordError(null);
    try {
      const v = await api.upload(file, pw);
      setDone(session?.mode === 'demo'
        ? `Demo draft created for ${v.party}. The file never left this device.`
        : `Draft voucher created for ${v.party}. Review it before anything posts to Tally.`);
      setFile(null);
      setPasswordNeeded(false); setFilePassword(''); setPasswordError(null);
      bump();
    } catch (e) {
      if (e instanceof ApiError && (e.errorCode === 'PASSWORD_REQUIRED' || e.errorCode === 'PASSWORD_INVALID')) {
        setPasswordNeeded(true);
        if (e.errorCode === 'PASSWORD_INVALID') {
          setPasswordError(e.message || 'Incorrect password. Please try again.');
        }
        setFilePassword('');
        return;
      }
      setError(e instanceof ApiError ? e.message : 'Upload failed. Your file is still selected — please try again.');
    } finally { setBusy(false); }
  };

  return (
    <ScrollView contentContainerStyle={s.wrap} keyboardShouldPersistTaps="handled">
      <Title>Add an accounting entry</Title>
      <Sub>Invoice, receipt, bank statement, Excel or CSV — any entry becomes a draft voucher you approve first.</Sub>
      <View style={{ height: 16 }} />
      {error ? <ErrorBox message={error} /> : null}
      {done ? (
        <Card style={{ backgroundColor: C.okBg, marginBottom: 16 }}>
          <Text style={s.doneText}>{done}</Text>
          <View style={{ height: 12 }} />
          <Btn label="Review draft" onPress={() => setTab('review')} />
        </Card>
      ) : null}
      <View style={s.grid}>
        {([['◎', 'Take photo', fromCamera], ['▦', 'Choose photo', fromLibrary], ['▤', 'Choose file', fromFiles]] as const).map(([g, label, fn]) => (
          <Pressable key={label} style={s.tile} onPress={() => { void fn(); }} accessibilityRole="button" accessibilityLabel={label}>
            <Text style={s.glyph}>{g}</Text><Text style={s.tileLabel}>{label}</Text>
          </Pressable>
        ))}
      </View>
      {file ? (
        <Card style={{ marginTop: 16 }}>
          {isImage ? <Image source={{ uri: file.uri }} style={s.preview} resizeMode="cover" accessibilityLabel="Selected image preview" /> : null}
          <Text style={s.fileName} numberOfLines={2}>{file.name}</Text>
          <View style={s.metaRow}>
            <Chip label={file.mimeType.split('/').pop()?.toUpperCase() ?? 'FILE'} />
            {file.size ? <Chip label={`${(file.size / 1024 / 1024).toFixed(2)} MB`} tone="ok" /> : null}
            {session?.mode === 'demo' ? <Chip label="Demo — stays on device" tone="warn" /> : null}
          </View>
          <View style={{ height: 14 }} />
          {passwordNeeded ? (
            <View style={{ marginBottom: 14 }}>
              <Sub>{file.name} is password-protected. Enter the password to unlock and upload it.</Sub>
              <View style={{ height: 10 }} />
              <Field
                label="File password"
                value={filePassword}
                onChangeText={(t) => { setFilePassword(t); if (passwordError) setPasswordError(null); }}
                secureTextEntry
                autoCapitalize="none"
                autoCorrect={false}
                placeholder="Enter file password (e.g. DOB / PAN)"
                error={passwordError ?? undefined}
              />
            </View>
          ) : null}
          <Btn
            label={busy
              ? 'Creating draft…'
              : passwordNeeded
                ? 'Unlock & upload'
                : session?.mode === 'demo'
                  ? 'Create demo draft'
                  : 'Upload & create draft'}
            onPress={() => {
              if (passwordNeeded && !filePassword.trim()) {
                setPasswordError('Enter the file password to unlock this file.');
                return;
              }
              void submit(passwordNeeded ? filePassword : undefined);
            }}
            busy={busy}
          />
          <View style={{ height: 10 }} />
          <Btn label="Remove" kind="ghost" onPress={() => { setFile(null); setPasswordNeeded(false); setFilePassword(''); setPasswordError(null); }} disabled={busy} />
        </Card>
      ) : (
        <Card style={{ marginTop: 16 }}>
          <Title>Tips for a clean draft</Title>
          <Sub>• Fill the frame, avoid glare, keep totals visible.{'\n'}• One invoice per photo works best.{'\n'}• Statements: Excel/CSV reads more accurately than a photo.</Sub>
        </Card>
      )}
      <Text style={s.privacy}>{session?.mode === 'demo'
        ? 'Demo restriction: files are never uploaded and no credits are used.'
        : 'Files go only to your configured server. Processing may be Local or Cloud depending on your workspace settings.'}</Text>
    </ScrollView>
  );
}
const s = StyleSheet.create({
  wrap: { padding: 20, paddingBottom: 36 },
  grid: { flexDirection: 'row', gap: 12 },
  tile: { flex: 1, backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: 18, paddingVertical: 20, alignItems: 'center' },
  glyph: { fontSize: 28, color: C.teal, fontWeight: '900' },
  tileLabel: { fontSize: 14, fontWeight: '800', color: C.ink, marginTop: 8, textAlign: 'center' },
  preview: { width: '100%', height: 220, borderRadius: 14, marginBottom: 14, backgroundColor: C.chip },
  fileName: { fontSize: 16, fontWeight: '800', color: C.ink },
  metaRow: { flexDirection: 'row', gap: 8, marginTop: 10, flexWrap: 'wrap' },
  doneText: { fontSize: 15, lineHeight: 22, color: C.ink, fontWeight: '600' },
  privacy: { color: C.muted, fontSize: 13, lineHeight: 19, marginTop: 18, textAlign: 'center' },
});
