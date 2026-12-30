# TallyBridge AI — mobile (Android + iOS, one codebase)

Expo / React Native / TypeScript. One codebase for Android and iOS; also runs
as a web preview for quick checks. **Scaffolded offline**: dependencies are
declared in `package.json` but were not installed in the authoring
environment (no Expo/Flutter toolchain there), so first run needs a network
install (below). Demo mode works with no server at all.

## Screens
Login (with restricted demo entry) · workspace switcher · Home (credits,
credits balance, connector summary, pending count) · Add entry (camera photo / photo
library / PDF-Excel-CSV via `expo-image-picker` + `expo-document-picker`) ·
Review (approve/reject with balance guard + confirm) · Queue
(pending/completed/rejected) · Tally connectors (status + 6-digit pairing) ·
Settings (server URL with https enforcement, test connection, account,
sign-out). Every list has loading, error-with-retry, empty and offline states.

## Demo mode restrictions (enforced in `src/api/demo.ts`, not just copy)
Invented sample data, in-memory only, amber banner on every screen. Files
never leave the device, approvals never post to Tally (marked `DEMO-ONLY`),
credits are fictional, pairing accepts only the sample code `000000`, and no
demo state is persisted or mixed into a signed-in workspace.

## Run it
```bash
cd mobile
npm install            # first time; needs network (~Expo SDK 52)
npx expo start         # then: a = Android emulator, i = iOS simulator, w = web
# On a physical phone: install Expo Go, scan the QR (same Wi-Fi).
npm run typecheck      # tsc --noEmit
npm run validate       # offline structural checks (no install needed)
```
Point the app at a server in **Settings → Server URL** (also reachable from
the login screen before first sign-in). The signed-in flow needs the platform
backend in [API_CONTRACT.md](API_CONTRACT.md) — that contract is **assumed**;
the current local web server does not implement it yet. Until it exists, use
demo mode, or run a stub implementing the contract.

## Build & store release (EAS)
```bash
npm i -g eas-cli       # or use npx eas-cli
eas login              # Expo account required
eas init               # creates the EAS project; put its id in app.json extra.eas.projectId
eas build --profile preview --platform all      # internal test builds
eas build --profile production --platform all   # store builds (.aab / .ipa)
eas submit --profile production --platform android   # / ios
```
Profiles are in `eas.json`. Camera/photo usage strings and Android
permissions are declared in `app.json`.

### Signing & store gaps (must be done by the account owner)
- **Expo/EAS account + project id**: `app.json` has placeholder
  `REPLACE_WITH_EAS_PROJECT_ID`; bundle id / package
  `ai.bridgeai.tallybridge` must be owned/registered by you.
- **Apple**: paid Apple Developer Program membership, App Store Connect app
  record, distribution certificate + provisioning profile (EAS can manage
  these once the account is connected), privacy nutrition labels, review notes
  (explain demo mode + give reviewer a test account or demo path).
- **Google**: Play Console developer account, upload keystore (EAS-managed or
  your own — losing it blocks updates), Data Safety form, target-API compliance.
- **Assets**: real app icon + splash + adaptive icon (none committed yet —
  Expo defaults apply), store screenshots, privacy-policy URL.
- **Backend**: production https API implementing `API_CONTRACT.md`, push
  notifications (not included), crash reporting, and account deletion flow
  (required by both stores if accounts exist).
- No build was produced or submitted from the authoring environment; nothing
  here has been run on a device yet.

## Layout
```
App.tsx                 entry (re-exports src/App)
src/App.tsx             shell + tab bar + demo banner
src/screens/            Login, WorkspaceSwitch, Home, Upload, Review, Queue, Connectors, Settings
src/components/         ui.tsx (buttons/cards/states), VoucherCard.tsx
src/api/client.ts       HTTP client for the assumed contract
src/api/demo.ts         restricted in-memory demo adapter (same interface)
src/storage/secure.ts   token in keychain/keystore; prefs in AsyncStorage
src/state/AppContext.tsx session, workspace, server URL
preview/index.html      static mock of the screens (not the app)
scripts/validate.mjs    offline checks: JSON, imports, required screens
```
