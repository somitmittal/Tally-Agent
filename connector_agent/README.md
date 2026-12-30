# Connector agent (outbound-only, runs next to TallyPrime)

The agent runs on the customer's machine. It **only makes outbound HTTPS
calls** to the Bridge AI control plane — pair, heartbeat, claim job,
complete/fail. It opens no listening socket, so no port forwarding,
static IP or firewall hole is needed, and Tally itself is only ever
talked to locally by the injected executor.

## Quick start

```bash
# 1. Admin creates a pairing code for the workspace + companies
#    (POST /api/platform/workspaces/{id}/pairing-codes) — valid 15 min, one use.
# 2. On the Tally machine:
python -m connector_agent --server https://app.example.com pair --code XXXX-XXXX-XXXX --name "Office PC"
python -m connector_agent --server https://app.example.com status
python -m connector_agent --server https://app.example.com run        # poll loop
python -m connector_agent --server https://app.example.com run --once # one cycle
```

Env fallbacks: `BRIDGE_SERVER_URL`, `BRIDGE_AGENT_STATE`
(default `~/.bridge-ai/agent-state.json`, mode `0600`),
`BRIDGE_TALLY_URL` (default `http://localhost:9000`), `BRIDGE_PAIRING_CODE`.
Plain HTTP servers are refused except localhost (development).

## Safety properties

- Pairing code is one-time and expires; the agent token + signing key are
  returned once and stored only in the `0600` state file. Tokens are
  never printed.
- Every job is HMAC-SHA256 verified, checked against lease expiry,
  workspace and the agent's **company ACL** before executing. Tampered,
  replayed-nonce or wrong-company jobs are refused.
- The result is written to local state **before** the completion call.
  A crash after posting to Tally but before the server ack replays the
  cached result on the next claim instead of posting twice.
- The default executor answers `ping` only. It never runs shell commands
  or code from a payload.

## Coordinator hook: real Tally executor

```python
from connector_agent import AgentConfig, ConnectorAgent, JobExecutionError

def tally_executor(envelope):
    # envelope: job_id, company_id, job_type, payload, idempotency_key...
    # Talk to local TallyPrime here (e.g. tally_client against
    # config.tally_url), honouring envelope["company_id"] and using
    # envelope["idempotency_key"] for duplicate protection in Tally.
    # Raise JobExecutionError(msg, retryable=False) for permanent errors
    # (bad ledger, closed period) and retryable=True for transient ones
    # (Tally not open). Return a JSON-serialisable dict result.
    ...

agent = ConnectorAgent(AgentConfig(server_url=..., state_path=...),
                       executor=tally_executor)
agent.run_forever()
```

Job types are an allowlist by construction: unknown types raise
`UnsupportedJobError` and dead-letter instead of executing.
