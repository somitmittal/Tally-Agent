# TallyBridge Connector (.exe)

Single-file Windows connector built from `main.go` (Go, no runtime
dependencies). The Docker image cross-compiles it to
`web/static/downloads/TallyBridge-Connector.exe` and the site serves
it at `/api/connector/download`.

User flow: download, double-click, paste the one-time pairing code
from Account > Connect Tally. It pairs, installs a per-user
auto-start entry (HKCU Run key, copy in `~/.bridge-ai/`), then runs
outbound-only: heartbeat, claim HMAC-signed jobs, execute against
TallyPrime's local XML gateway (localhost:9000), report results.
No listening socket. Unsigned for now — Windows SmartScreen may
warn (More info > Run anyway) until a code-signing certificate is
added.

Build manually:
`CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags="-s -w" -o TallyBridge-Connector.exe .`

Commands: (no args) pair-if-needed + run; `pair --code XXXX`;
`status`; `--once`; flags `--server`, `--tally-url`, `--name`.
