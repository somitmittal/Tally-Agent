# Bridge connector — Windows installer (scaffolding)

Status, honestly: **scaffolding, not a shipped signed installer.**
Nothing here is code-signed. What customers can download today is the
unsigned developer bundle from the server's `/connector` page
(`/api/connector/download`, built by `connector_agent/bundle.py`,
SHA-256 published) — Python source with a one-click Windows install
script (`install-connector.bat`/`.ps1`: venv + requests/defusedxml +
Desktop/Start Menu/Startup shortcuts + optional pairing).
The pairing wizards tell customers exactly that. Do not distribute a
signed-installer build from this folder until the release checklist
below is done on a real Windows machine with real TallyPrime.

## What is here

| File | Purpose |
|---|---|
| `bridge_connector.spec` | PyInstaller spec: one-file `BridgeConnector.exe` from `connector_agent/__main__.py` (console build today; tray build is a TODO below). |
| `install.ps1` | Per-user install: copies the exe to `%LOCALAPPDATA%\BridgeAI\Connector`, writes a config stub, creates Start Menu + Startup shortcuts, registers an uninstall entry. No admin rights, no inbound firewall rule (outbound HTTPS only). |
| `uninstall.ps1` | Removes shortcuts, install dir and uninstall entry. Keeps the paired state file unless `-RemoveState` is passed. |
| `tray_service_notes.md` | Tray-app vs Windows-service decision, and why tray-per-user is the default for Tally PCs. |
| `auto_update_stub.py` | Honest auto-update stub: checks a version manifest if configured, never downloads or executes anything. |

## Build (on Windows, from the repo root)

```powershell
py -m venv .venv-connector
.venv-connector\Scripts\pip install pyinstaller
.venv-connector\Scripts\pyinstaller connector_agent\installer\bridge_connector.spec
# -> dist\BridgeConnector.exe
powershell -ExecutionPolicy Bypass -File connector_agent\installer\install.ps1 -ExePath dist\BridgeConnector.exe -ServerUrl https://app.example.com
```

Then pair from the pairing wizard (customer account menu or admin
console): mint a one-time code, run the pair + run commands it shows
on the Tally PC, and watch for the agent heartbeat. Until the tray UI
exists, pairing is that documented CLI flow — that gap is the main
thing between this scaffolding and a customer-ready installer.

## Code signing (needs a certificate — operator step)

No certificate exists yet, so every build is unsigned and says so.
To ship a signed installer:

1. Buy an OV or EV code-signing certificate for the legal entity
   (EV gives instant SmartScreen reputation; OV builds it over
   downloads). Store the key on the token/HSM the CA requires —
   never in git or CI secrets as a raw .pfx if avoidable.
2. Build on Windows (above), then sign exe + installer with
   `signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 BridgeConnector.exe`
   (timestamping keeps signatures valid after cert expiry).
3. Verify: `signtool verify /pa BridgeConnector.exe` and
   `Get-AuthenticodeSignature` shows `Valid`; `install.ps1
   -RequireSigned` then passes its gate.
4. Publish SHA-256 + signer name on the connector page; flip
   `signed` in `connector_agent/bundle.py` only for the signed
   artifact, never for the source bundle.
5. Auto-update must verify the signature + signed manifest before
   executing anything (stub today: `auto_update_stub.py`).

Until then customers get the unsigned bundle + `verify-bundle.ps1`
hash check, labelled exactly that way.

## Release checklist (before any customer download)

- [ ] Tray UI: pairing-code entry, server address, status, Test connection, logs view.
- [ ] Build on Windows; smoke-test pair/heartbeat/job against a staging server.
- [ ] Real TallyPrime smoke test (masters fetch + optional voucher post + duplicate replay).
- [ ] Code-sign the exe and installer (unsigned downloads will trip SmartScreen).
- [ ] Host the download over HTTPS with a published SHA-256; wire the wizard link to it.
- [ ] Auto-update: signed manifest + signed payload + rollback (see stub — not implemented).
- [ ] Uninstall/upgrade test preserving the paired state file.
