# Tray app vs Windows service — decision notes

Default: **per-user tray app, started at logon** (Startup shortcut from
`install.ps1`). Reasons specific to Tally PCs:

- TallyPrime itself is a per-user desktop app; the connector only has
  work to do while a user is logged in and a company is open. A service
  running as SYSTEM/NETWORK SERVICE would talk to Tally in a different
  session and could not show pairing/status UI to the accountant.
- Per-user install needs no admin rights — CA-firm staff often cannot
  get IT to approve a service install, and an unsigned service binary
  is a bigger trust ask than a tray app.
- State file (`%USERPROFILE%\.bridge-ai\agent-state.json`, 0600-equivalent
  ACL) stays inside the user's profile.

Tray UI to build (the gap between scaffolding and shippable):

1. First-run wizard: server address → pairing code → company check →
   Test connection (heartbeat + masters fetch) → done.
2. Status icon: paired/online, last heartbeat, queued jobs, last error.
3. Menu: Open logs, Test connection, Pause/resume, Re-pair, Quit.
4. Never print or display the agent token/signing key.

Windows service remains an option for always-on server installs of
Tally (multi-user / Tally Server): same exe with a `service` subcommand
via pywin32, running as a dedicated low-privilege account, state under
`%PROGRAMDATA%\BridgeAI`. Do not build it until a customer actually
runs Tally that way; the job protocol is identical either way.
